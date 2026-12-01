"""Suivi de la liste de courses HA ↔ panier Auchan, et détection d'une commande passée sur le site.

À chaque mise à jour du panier (`async_suivre` écoute le coordinateur), dans cet ordre :
1. Détection : le dernier panier vu (`memoire.dernier_panier_non_vide`, gardé sur disque) était non vide et le panier
   lu est vide, sans écriture de HA → attente d'une commande (`memoire.attente_commande`). La même règle s'applique
   au chargement de l'entrée (commande passée pendant une session perdue, un arrêt ou un rechargement), avant la
   lecture de la base des commandes. Fenêtre de date de la commande cherchée : de la veille du dernier jour où le
   panier a été vu non vide jusqu'à aujourd'hui (`memoire.debut_fenetre`), 10 jours au plus. Au chargement, sans
   liste de courses réglée, l'état du panier et l'attente sont oubliés ; avec une autre liste que la précédente,
   aucune attente n'est posée (la base est seulement relue).
2. Pendant l'attente : la liste est lue d'abord (illisible → aucune requête) ; puis une lecture de l'historique des
   commandes (au plus une par mise à jour du panier). Une commande `AROM-…` absente de `commandes_vues`, non annulée
   et datée dans la fenêtre → les articles cochés sont retirés de la liste (sauf ceux dont le produit lié est au
   panier), les liens oubliés. Les autres commandes lues sont fusionnées dans `commandes_vues`. Historique lisible
   sans commande déclenchante → on attend encore, 1 h après le vidage au plus (la commande peut apparaître en
   retard), puis vidage à la main : fin de l'attente et suivi normal. Liste ou historique illisible, suppression
   refusée → l'attente continue, 24 h au plus ; ensuite tout reste coché (rien supprimé, rien décoché).
3. Hors attente, panier non vide : un produit lié, coché par l'intégration, sort du panier sans écriture de HA →
   une lecture de l'historique (commande puis nouveau panier commencé entre deux lectures). Commande déclenchante →
   comme en 2 ; sinon les commandes lues sont fusionnées, puis suivi normal.
4. Suivi : un article lié dont le produit est au panier est coché ; sorti du panier, il redevient à faire s'il avait
   été coché par l'intégration, et le souvenir de son libellé (`memoire.souvenirs`) est oublié s'il désigne ce
   produit (pas de commande : l'association n'est plus sûre) ; un article disparu de la liste perd son lien (pas si
   la liste revient vide : ce peut être une resynchronisation). Rien n'est écrit dans la liste si elle montre
   déjà le bon état.

Rien de la liste, du panier ni d'Auchan dans les journaux : des comptes et des types d'exception seulement.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .const import OPT_SHOPPING_LIST
from .core.matching import normalize_label
from .core.parsing.orders import sans_accents
from .errors import executer

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AuchanConfigEntry
    from .core.client import AuchanClient
    from .core.models import Cart, OrderHistory
    from .memoire import Memoire

_LOGGER = logging.getLogger(__name__)

# Attente d'une commande au plus 24 h après un panier vidé hors HA (liste ou historique illisible entre-temps).
ATTENTE_MAX = timedelta(hours=24)
# Historique lisible sans commande récente : on la cherche encore 1 h après le vidage (elle peut apparaître en retard).
ATTENTE_HISTORIQUE = timedelta(hours=1)
# Profondeur de l'historique lu (`orders.recent()`) : la fenêtre de date ne remonte pas plus loin.
FENETRE_MAX = timedelta(days=10)

FAIT = "completed"
A_FAIRE = "needs_action"


async def async_lire_liste(hass: HomeAssistant, entity_id: str) -> list[dict[str, Any]] | None:
    """Articles de la liste de courses (`todo.get_items`) ; None si elle n'existe pas, est indisponible ou illisible."""
    etat = hass.states.get(entity_id)
    if etat is None or etat.state == STATE_UNAVAILABLE:
        return None
    try:
        reponse = await hass.services.async_call(
            "todo",
            "get_items",
            {},
            target={"entity_id": entity_id},
            blocking=True,
            return_response=True,
        )
    except HomeAssistantError as err:
        _LOGGER.debug("Liste de courses illisible (%s)", type(err).__name__)
        return None
    items = (reponse or {}).get(entity_id, {}).get("items")
    return items if isinstance(items, list) else None


async def async_statut(hass: HomeAssistant, entity_id: str, uid: str, statut: str) -> bool:
    """Coche (`completed`) ou remet à faire (`needs_action`) un article ; False si la liste a refusé."""
    try:
        await hass.services.async_call(
            "todo", "update_item", {"item": uid, "status": statut}, target={"entity_id": entity_id}, blocking=True
        )
    except HomeAssistantError as err:
        _LOGGER.warning("Article de la liste de courses non modifié (%s)", type(err).__name__)
        return False
    return True


@callback
def async_suivre(hass: HomeAssistant, entry: AuchanConfigEntry) -> Callable[[], None]:
    """Écoute le coordinateur du panier : chaque nouveau panier lancé dans `async_apres_panier` (tâche de l'entrée).

    Une relecture échouée (données inchangées) ne compte pas. L'écriture de HA est relevée au moment de la mise à
    jour : la tâche s'exécute plus tard, quand l'écriture est finie.
    """
    runtime = entry.runtime_data
    dernier: dict[str, Cart | None] = {"panier": runtime.cart.data}

    @callback
    def sur_mise_a_jour() -> None:
        apres = runtime.cart.data
        avant = dernier["panier"]
        if apres is None or apres is avant or not runtime.cart.last_update_success:
            return
        dernier["panier"] = apres
        entry.async_create_background_task(
            hass,
            async_apres_panier(hass, entry, avant, apres, ecriture_ha=runtime.ecriture_ha),
            "auchan_drive_suivi_du_panier",
        )

    return runtime.cart.async_add_listener(sur_mise_a_jour)


def aujourd_hui() -> date:
    """Jour local de Home Assistant."""
    return dt_util.now().date()


def noter_le_panier(memoire: Memoire, panier: Cart, *, ecriture_ha: bool) -> bool:
    """Étape 1 : dernier panier vu (vide / non vide) et début de l'attente ; True si la mémoire a changé.

    `dernier_panier_non_vide` n'est réécrit que si le panier passe de vide à non vide (ou l'inverse), ou change de
    jour. Panier vide hors écriture de HA alors que le dernier vu était non vide → attente d'une commande.
    """
    if panier.lines:
        jour = aujourd_hui().isoformat()
        if memoire.dernier_panier_non_vide == jour:
            return False
        memoire.dernier_panier_non_vide = jour
        return True
    dernier = memoire.dernier_panier_non_vide
    if dernier is None:
        return False
    if not ecriture_ha and memoire.attente_commande is None:
        memoire.attente_commande = dt_util.utcnow().timestamp()
        memoire.debut_fenetre = (_jour(dernier) - timedelta(days=1)).isoformat()
        _LOGGER.debug("Panier vidé hors de Home Assistant : recherche d'une commande")
    memoire.dernier_panier_non_vide = None
    return True


def preparer_au_chargement(memoire: Memoire, liste: str | None, panier: Cart) -> bool:
    """Chargement de l'entrée : état du panier et attente selon la liste de courses réglée ; True si changé.

    Sans liste : dernier panier vu et attente oubliés (rien n'est suivi, ils vieilliraient). Autre liste que celle
    suivie avant : ils sont oubliés aussi, la nouvelle liste est notée (la base des commandes sera relue). Même
    liste : `noter_le_panier` (panier lu vide après un panier non vide → attente).
    """
    change = False
    if not liste or memoire.liste_suivie != liste:
        if (memoire.dernier_panier_non_vide, memoire.attente_commande, memoire.debut_fenetre) != (None, None, None):
            memoire.dernier_panier_non_vide = memoire.attente_commande = memoire.debut_fenetre = None
            change = True
        if not liste:
            return change
        memoire.liste_suivie = liste
        change = True
    return noter_le_panier(memoire, panier, ecriture_ha=False) or change


async def async_apres_panier(
    hass: HomeAssistant,
    entry: AuchanConfigEntry,
    avant: Cart | None,
    apres: Cart,
    *,
    ecriture_ha: bool | None = None,
) -> None:
    """Détection de commande puis suivi de la liste (voir le module) ; sans liste de courses réglée, rien."""
    liste: str | None = entry.options.get(OPT_SHOPPING_LIST)
    if not liste:
        return
    runtime = entry.runtime_data
    if ecriture_ha is None:
        ecriture_ha = runtime.ecriture_ha
    memoire = runtime.memoire
    async with runtime.suivi_verrou:
        # Fenêtre d'une commande suivie d'un nouveau panier : lue avant que le panier du jour ne soit noté.
        dernier = memoire.dernier_panier_non_vide
        if noter_le_panier(memoire, apres, ecriture_ha=ecriture_ha):
            memoire.async_save()
        if memoire.attente_commande is not None:
            # Au plus une lecture de l'historique par mise à jour du panier : pas d'étape 3 après l'attente.
            if await _async_attente(hass, entry, liste, apres):
                await _async_suivre_les_liens(hass, liste, apres, memoire)
            return
        if not ecriture_ha and apres.lines and _sorties(memoire, apres):
            debut = _jour(dernier) - timedelta(days=1) if dernier else aujourd_hui() - timedelta(days=1)
            if await _async_sortie_du_panier(hass, entry, liste, apres, debut):
                return
        await _async_suivre_les_liens(hass, liste, apres, memoire)


def _jour(iso: str) -> date:
    try:
        return date.fromisoformat(iso)
    except ValueError:
        return aujourd_hui()


def _sorties(memoire: Memoire, apres: Cart) -> bool:
    """Un produit lié, coché par l'intégration, n'est plus au panier."""
    return any(
        lien.get("coche_par_nous") and apres.line_for(str(lien.get("product_id"))) is None
        for lien in memoire.liens.values()
    )


async def _async_lire_historique(hass: HomeAssistant, entry: AuchanConfigEntry) -> OrderHistory | None:
    """Une lecture de l'historique ; None si illisible (réseau, session, blocage) ou non reconnu."""

    def lire(client: AuchanClient) -> OrderHistory:
        return client.orders.recent()

    try:
        historique = await executer(hass, entry, lire, echec="erreur_auchan")
    except HomeAssistantError as err:
        # Le panier n'en souffre pas.
        _LOGGER.debug("Historique des commandes illisible (%s)", type(err).__name__)
        return None
    if historique.unknown:
        _LOGGER.debug("Historique des commandes non reconnu")
        return None
    return historique


def _declenchantes(memoire: Memoire, historique: OrderHistory, debut: date) -> tuple[list[str], set[str]]:
    """Commandes nouvelles, non annulées, datées de `debut` à aujourd'hui ; et les nouvelles sans date lisible."""
    vues = memoire.commandes_vues or []
    fin = aujourd_hui()
    debut = max(debut, fin - FENETRE_MAX)
    candidates = [o for o in historique.orders if o.order_id not in vues and not est_annulee(o.state)]
    declenchantes = [o.order_id for o in candidates if o.date is not None and debut <= o.date <= fin]
    sans_date = {o.order_id for o in candidates if o.date is None}
    return declenchantes, sans_date


async def _async_retirer_les_coches(
    hass: HomeAssistant, liste: str, items: list[dict[str, Any]], apres: Cart, memoire: Memoire
) -> bool:
    """Commande passée : articles cochés retirés de la liste, sauf ceux liés à un produit du panier actuel (nouveau
    panier commencé) ; leurs liens sont gardés, les autres oubliés. False si la liste a refusé (rien n'est changé)."""
    gardes = {uid for uid, lien in memoire.liens.items() if apres.line_for(str(lien.get("product_id"))) is not None}
    coches = [i["uid"] for i in items if i.get("status") == FAIT and i.get("uid") and i["uid"] not in gardes]
    if coches:
        try:
            await hass.services.async_call(
                "todo", "remove_item", {"item": coches}, target={"entity_id": liste}, blocking=True
            )
        except HomeAssistantError as err:
            _LOGGER.warning("Articles cochés non retirés de la liste de courses (%s)", type(err).__name__)
            return False
    memoire.liens = {uid: lien for uid, lien in memoire.liens.items() if uid in gardes}
    _LOGGER.info("Commande passée sur le site : %d article(s) coché(s) retiré(s) de la liste de courses", len(coches))
    return True


async def _async_attente(hass: HomeAssistant, entry: AuchanConfigEntry, liste: str, apres: Cart) -> bool:
    """Étape 2 : liste lue, puis une lecture de l'historique. True : attente finie sans commande, suivi normal."""
    memoire = entry.runtime_data.memoire
    debut_attente = memoire.attente_commande
    assert debut_attente is not None

    items = await async_lire_liste(hass, liste)
    if items is None:
        # Liste illisible : aucune requête vers Auchan, elle ne servirait à rien.
        _LOGGER.debug("Liste de courses illisible : nouvel essai à la prochaine lecture du panier")
        _fin_d_attente_si_trop_longue(memoire, apres)
        return False
    historique = await _async_lire_historique(hass, entry)
    if historique is None:
        _fin_d_attente_si_trop_longue(memoire, apres)
        return False

    identifiants = [o.order_id for o in historique.orders]
    if memoire.commandes_vues is None:
        # Pas de base : impossible de dire quelle commande est nouvelle. Elle est posée ; rien supprimé, rien décoché.
        fusionner_commandes(memoire, identifiants)
        _laisser_coches(memoire, apres)
        _finir_l_attente(memoire)
        _LOGGER.info("Historique des commandes lu pour la première fois : liste de courses laissée telle quelle")
        return False

    if memoire.debut_fenetre is not None:
        debut = _jour(memoire.debut_fenetre)
    else:  # attente posée par une version précédente
        debut = dt_util.as_local(dt_util.utc_from_timestamp(debut_attente)).date() - timedelta(days=1)
    declenchantes, sans_date = _declenchantes(memoire, historique, debut)

    if not declenchantes:
        # Date illisible : ne déclenche pas, et n'entre dans la base qu'à la fin de l'attente.
        if fusionner_commandes(memoire, [i for i in identifiants if i not in sans_date]):
            memoire.async_save()
        if dt_util.utcnow().timestamp() - debut_attente < ATTENTE_HISTORIQUE.total_seconds():
            _LOGGER.debug("Aucune commande récente dans l'historique : nouvel essai à la prochaine lecture du panier")
            return False
        fusionner_commandes(memoire, identifiants)
        _finir_l_attente(memoire)
        _LOGGER.debug("Aucune commande depuis une heure : panier vidé à la main")
        return True

    if not await _async_retirer_les_coches(hass, liste, items, apres, memoire):
        _fin_d_attente_si_trop_longue(memoire, apres, identifiants)
        return False
    fusionner_commandes(memoire, identifiants)
    _finir_l_attente(memoire)
    return False


async def _async_sortie_du_panier(
    hass: HomeAssistant, entry: AuchanConfigEntry, liste: str, apres: Cart, debut: date
) -> bool:
    """Étape 3 : produit coché par nous sorti d'un panier non vide. True : traité (commande), pas de suivi normal."""
    memoire = entry.runtime_data.memoire
    items = await async_lire_liste(hass, liste)
    if items is None:
        return True  # liste illisible : aucune requête, rien à suivre ; nouvel essai à la prochaine lecture
    coches = {i.get("uid") for i in items if i.get("status") == FAIT}
    if not any(
        uid in coches and lien.get("coche_par_nous") and apres.line_for(str(lien.get("product_id"))) is None
        for uid, lien in memoire.liens.items()
    ):
        return False  # aucun article encore coché à décocher : pas de requête, suivi normal
    historique = await _async_lire_historique(hass, entry)
    if historique is None:
        return False  # pas d'attente : suivi normal (décochage)
    identifiants = [o.order_id for o in historique.orders]
    if memoire.commandes_vues is None:
        declenchantes: list[str] = []
    else:
        declenchantes, _ = _declenchantes(memoire, historique, debut)
    if not declenchantes:
        if fusionner_commandes(memoire, identifiants):
            memoire.async_save()
        return False
    if not await _async_retirer_les_coches(hass, liste, items, apres, memoire):
        # Commande prouvée mais liste qui refuse : tout reste coché, une seule fois (pas de lecture sans fin).
        _laisser_coches(memoire, apres)
    fusionner_commandes(memoire, identifiants)
    memoire.async_save()
    return True


def _finir_l_attente(memoire: Memoire) -> None:
    memoire.attente_commande = None
    memoire.debut_fenetre = None
    memoire.async_save()


def fusionner_commandes(memoire: Memoire, identifiants: list[str]) -> bool:
    """Ajoute à `commandes_vues` les identifiants absents (ordre gardé) ; True si la base a changé."""
    vues = memoire.commandes_vues
    ajouts = [i for i in dict.fromkeys(identifiants) if vues is None or i not in vues]
    if vues is not None and not ajouts:
        return False
    memoire.commandes_vues = [*(vues or []), *ajouts]
    return True


def est_annulee(etat: str | None) -> bool:
    """« Annulée », « Annulee », « Commande annulée »… : sans accents ni casse."""
    return "annul" in sans_accents(etat or "")


def _fin_d_attente_si_trop_longue(memoire: Memoire, apres: Cart, identifiants: list[str] | None = None) -> None:
    """Au-delà de 24 h (liste ou historique illisible, suppression refusée) : fin de l'attente, tout reste coché,
    commandes lues fusionnées dans la base, une ligne de journal."""
    debut = memoire.attente_commande
    if debut is None or dt_util.utcnow().timestamp() - debut < ATTENTE_MAX.total_seconds():
        return
    _laisser_coches(memoire, apres)
    if identifiants:
        fusionner_commandes(memoire, identifiants)
    _finir_l_attente(memoire)
    _LOGGER.warning("Commande non vérifiée depuis 24 h : liste de courses laissée telle quelle")


def _laisser_coches(memoire: Memoire, apres: Cart) -> None:
    """Commande ni prouvée ni exclue : les articles cochés par nous hors du panier restent cochés pour de bon."""
    for lien in memoire.liens.values():
        if apres.line_for(str(lien.get("product_id"))) is None:
            lien["coche_par_nous"] = False


async def _async_suivre_les_liens(hass: HomeAssistant, liste: str, apres: Cart, memoire: Memoire) -> None:
    """Étape 3 : chaque lien suit le panier ; aucune écriture si la liste montre déjà le bon état."""
    if not memoire.liens:
        return
    items = await async_lire_liste(hass, liste)
    if not items:
        # Illisible, ou vide alors que des articles sont liés (resynchronisation passagère ?) : rien n'est oublié.
        return
    par_uid = {i.get("uid"): i for i in items}
    change = False
    for uid, lien in list(memoire.liens.items()):
        item = par_uid.get(uid)
        if item is None:
            del memoire.liens[uid]  # article supprimé de la liste : lien oublié
            change = True
            continue
        fait = item.get("status") == FAIT
        if apres.line_for(str(lien.get("product_id"))) is not None:
            if not fait and await async_statut(hass, liste, uid, FAIT):
                lien["coche_par_nous"] = True
                change = True
        elif lien.get("coche_par_nous"):
            # Coché par l'intégration, sorti du panier : à faire de nouveau. Coché à la main : jamais touché.
            if not fait or await async_statut(hass, liste, uid, A_FAIRE):
                lien["coche_par_nous"] = False
                _oublier_le_souvenir(memoire, lien, item)
                change = True
    if change:
        memoire.async_save()


def _oublier_le_souvenir(memoire: Memoire, lien: dict[str, Any], item: dict[str, Any]) -> None:
    """Produit sorti du panier hors commande : le libellé n'y est plus associé (souvenir oublié s'il le désigne).

    Un souvenir n'est gardé que si le produit a été commandé (détection de commande) ou est encore au panier. Clés :
    le libellé au moment de l'envoi et le libellé actuel de l'article.
    """
    for libelle in (lien.get("libelle"), item.get("summary")):
        cle = normalize_label(str(libelle)) if libelle else ""
        souvenir = memoire.souvenirs.get(cle) if cle else None
        if isinstance(souvenir, dict) and str(souvenir.get("product_id")) == str(lien.get("product_id")):
            del memoire.souvenirs[cle]

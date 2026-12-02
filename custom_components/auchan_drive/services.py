"""Actions du domaine : `auchan_drive.rechercher` et `auchan_drive.detail` (fiche produit), réponse seule ;
`auchan_drive.regler_quantite`, `auchan_drive.envoyer` (article de la liste de courses → panier) et
`auchan_drive.ajouter_favori` (produit → liste Auchan des favoris).

Enregistrées une fois pour le domaine (`async_setup`) ; chacune vise l'entrée chargée, ou celle de `config_entry_id`
s'il y a plusieurs comptes. Toute requête passe par `run()` (verrou, rythme, blocage DataDome, session), et les
erreurs sont traduites par le même code que la liste « Panier Auchan » (`errors.executer`).
"""

from __future__ import annotations

import copy
import time
import unicodedata
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv

from .const import (
    DETAIL_CACHE_MAX,
    DETAIL_CACHE_TTL,
    DOMAIN,
    OPT_SHOPPING_LIST,
    SEARCH_CACHE_TTL,
    SEARCH_MAX_PER_WINDOW,
    SEARCH_MAX_RESULTS,
    SEARCH_WINDOW,
)
from .coordinator import ecriture_ha
from .core.cart_service import set_quantity
from .core.catalog import REFERENCE_RE
from .core.errors import ApiError, CartChanged
from .core.limits import MAX_QTY_PER_LINE
from .core.matching import candidates, normalize_label
from .core.models import UpdateResult
from .correspondances import ETAT_FAVORI, ETAT_PANIER, calculer
from .errors import erreur, erreur_de_saisie, executer, verifier_disponible
from .formats import fiche, produit, vignette
from .suivi import A_FAIRE, FAIT, async_lire_liste, async_statut

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AuchanConfigEntry, AuchanRuntime
    from .core.client import AuchanClient
    from .core.models import CartLine, Product, ProductDetail

SERVICE_RECHERCHER = "rechercher"
SERVICE_REGLER_QUANTITE = "regler_quantite"
SERVICE_ENVOYER = "envoyer"
SERVICE_AJOUTER_FAVORI = "ajouter_favori"
SERVICE_DETAIL = "detail"

CONF_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_UID = "uid"
ATTR_TEXTE = "texte"
ATTR_PRODUCT_ID = "product_id"
ATTR_OFFER_ID = "offer_id"
ATTR_QUANTITE = "quantite"
ATTR_QUANTITE_ACTUELLE = "quantite_actuelle"
ATTR_REFERENCE = "reference"

# Quantité que l'appelant croit au panier : une ligne a pu être montée au-delà de 12 ailleurs (99 avec « force »).
MAX_QUANTITE_ACTUELLE = 99

# Identifiants d'Auchan (UUID) : lettres, chiffres et tirets seulement ; rien qui puisse changer le chemin d'une URL.
_IDENTIFIANT = vol.All(cv.string, vol.Match(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$"))


def _texte(valeur: Any) -> str:
    """Texte de recherche nettoyé : espaces de bord retirés, espaces internes réduits à un seul."""
    return " ".join(cv.string(valeur).split())


def _entier(valeur: Any) -> int:
    """Nombre entier (« 3 », 3, 3.0) ; les bornes sont vérifiées par l'action, avec un message traduit."""
    if isinstance(valeur, bool):
        raise vol.Invalid("nombre entier attendu")
    try:
        nombre = float(valeur)
    except TypeError, ValueError:
        raise vol.Invalid("nombre entier attendu") from None
    if not nombre.is_integer():
        raise vol.Invalid("nombre entier attendu")
    return int(nombre)


SCHEMA_RECHERCHER = vol.Schema(
    {
        vol.Optional(CONF_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_TEXTE): vol.All(_texte, vol.Length(min=2, max=100)),
    }
)
SCHEMA_REGLER_QUANTITE = vol.Schema(
    {
        vol.Optional(CONF_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_PRODUCT_ID): _IDENTIFIANT,
        vol.Required(ATTR_OFFER_ID): _IDENTIFIANT,
        vol.Required(ATTR_QUANTITE): _entier,
        vol.Optional(ATTR_QUANTITE_ACTUELLE): vol.All(_entier, vol.Range(min=0, max=MAX_QUANTITE_ACTUELLE)),
    }
)
SCHEMA_ENVOYER = vol.Schema(
    {
        vol.Optional(CONF_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_UID): vol.All(cv.string, vol.Length(min=1, max=255)),
        # Produit choisi (les deux ensemble) ; sans eux, celui que propose le capteur « Correspondances ».
        vol.Inclusive(ATTR_PRODUCT_ID, "produit"): _IDENTIFIANT,
        vol.Inclusive(ATTR_OFFER_ID, "produit"): _IDENTIFIANT,
    }
)
SCHEMA_AJOUTER_FAVORI = vol.Schema(
    {
        vol.Optional(CONF_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_PRODUCT_ID): _IDENTIFIANT,
    }
)
SCHEMA_DETAIL = vol.Schema(
    {
        vol.Optional(CONF_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_PRODUCT_ID): _IDENTIFIANT,
        # Référence de la fiche (« C1163407 », champ `reference` de `rechercher`) : une requête de moins.
        vol.Optional(ATTR_REFERENCE): vol.All(cv.string, vol.Match(rf"^{REFERENCE_RE.pattern}$")),
    }
)


def normaliser(texte: str) -> str:
    """Clé du cache : minuscules, sans accents, espaces réduits (« Lait  Demi-Écrémé » = « lait demi-ecreme »)."""
    decompose = unicodedata.normalize("NFKD", texte.casefold())
    sans_accents = "".join(c for c in decompose if not unicodedata.combining(c))
    return " ".join(sans_accents.split())


def _entree(hass: HomeAssistant, call: ServiceCall) -> AuchanConfigEntry:
    """Entrée visée : celle de `config_entry_id`, sinon la seule entrée chargée."""
    entry_id = call.data.get(CONF_CONFIG_ENTRY_ID)
    if entry_id is not None:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise erreur_de_saisie("entree_introuvable")
        return entry
    entrees = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entrees:
        raise erreur_de_saisie("aucune_entree")
    if len(entrees) > 1:
        raise erreur_de_saisie("plusieurs_entrees")
    return entrees[0]


def _depuis_le_cache(runtime: AuchanRuntime, cle: str, maintenant: float) -> dict[str, Any] | None:
    trouve = runtime.recherches.get(cle)
    if trouve is None or maintenant - trouve[0] >= SEARCH_CACHE_TTL.total_seconds():
        return None
    return trouve[1]


def _avec_les_favoris(runtime: AuchanRuntime, texte: str, reponse: dict[str, Any]) -> dict[str, Any]:
    """Favoris correspondant au texte d'abord (`favori: true`), puis les résultats du site sans doublon ; 10 au plus.

    Réponse neuve à chaque appel : un script qui la modifie ne touche pas au cache (résultats du site seulement).
    Les favoris sont ceux du coordinateur (aucune requête de plus).
    """
    favoris = [produit(p, favori=True) for p in candidates(texte, runtime.favoris)]
    deja = {p["product_id"] for p in favoris}
    site = [dict(p) for p in reponse["produits"] if p["product_id"] not in deja]
    return {"produits": [*favoris, *site][:SEARCH_MAX_RESULTS]}


def _compter_une_recherche(runtime: AuchanRuntime, maintenant: float) -> None:
    """Note une recherche envoyée à Auchan ; au-delà de 6 dans la minute, refus sans requête."""
    fenetre = SEARCH_WINDOW.total_seconds()
    runtime.recherches_envoyees[:] = [t for t in runtime.recherches_envoyees if maintenant - t < fenetre]
    if len(runtime.recherches_envoyees) >= SEARCH_MAX_PER_WINDOW:
        raise erreur("trop_de_recherches", max=str(SEARCH_MAX_PER_WINDOW))
    runtime.recherches_envoyees.append(maintenant)


async def _async_rechercher(call: ServiceCall) -> ServiceResponse:
    hass = call.hass
    entry = _entree(hass, call)
    runtime = entry.runtime_data
    texte: str = call.data[ATTR_TEXTE]
    cle = normaliser(texte)
    # Entrée bloquée ou session perdue : refus même si la réponse est en cache (aucune requête dans les deux cas).
    verifier_disponible(hass, entry)

    reponse = _depuis_le_cache(runtime, cle, time.monotonic())
    if reponse is None:
        _compter_une_recherche(runtime, time.monotonic())

        def job(client: AuchanClient) -> list[Product]:
            return client.catalog.search(texte)

        produits = await executer(hass, entry, job, echec="echec_recherche")
        reponse = {"produits": [produit(p) for p in produits[:SEARCH_MAX_RESULTS]]}
        maintenant = time.monotonic()
        # Entrées périmées retirées à chaque ajout : le cache ne grossit pas indéfiniment.
        for ancienne in [k for k in runtime.recherches if _depuis_le_cache(runtime, k, maintenant) is None]:
            del runtime.recherches[ancienne]
        runtime.recherches[cle] = (maintenant, reponse)
    return _avec_les_favoris(runtime, texte, reponse)


def _fiche_du_cache(runtime: AuchanRuntime, product_id: str, maintenant: float) -> dict[str, Any] | None:
    trouve = runtime.fiches.get(product_id)
    if trouve is None or maintenant - trouve[0] >= DETAIL_CACHE_TTL.total_seconds():
        return None
    return trouve[1]


def _garder_la_fiche(runtime: AuchanRuntime, product_id: str, reponse: dict[str, Any], maintenant: float) -> None:
    """Fiche mise en cache ; fiches périmées retirées, puis les plus anciennes au-delà de `DETAIL_CACHE_MAX`."""
    fiches = runtime.fiches
    for ancienne in [k for k in fiches if _fiche_du_cache(runtime, k, maintenant) is None]:
        del fiches[ancienne]
    fiches.pop(product_id, None)
    while len(fiches) >= DETAIL_CACHE_MAX:
        del fiches[min(fiches, key=lambda k: fiches[k][0])]
    fiches[product_id] = (maintenant, reponse)


async def _async_detail(call: ServiceCall) -> ServiceResponse:
    """Fiche produit : référence donnée (une requête) ou lue dans la vignette du produit (deux requêtes)."""
    hass = call.hass
    entry = _entree(hass, call)
    runtime = entry.runtime_data
    product_id: str = call.data[ATTR_PRODUCT_ID]
    reference: str | None = call.data.get(ATTR_REFERENCE)
    # Entrée bloquée ou session perdue : refus même si la fiche est en cache (aucune requête dans les deux cas).
    verifier_disponible(hass, entry)

    reponse = _fiche_du_cache(runtime, product_id, time.monotonic())
    if reponse is None:

        def job(client: AuchanClient) -> ProductDetail | None:
            # 404 (vignette ou fiche) ou vignette sans lien de fiche : produit introuvable, pas une panne.
            try:
                ref = reference or client.catalog.product_reference(product_id)
                return client.catalog.detail(ref) if ref else None
            except ApiError as err:
                if err.status == 404:
                    return None
                raise

        detail = await executer(hass, entry, job, echec="echec_detail")
        if detail is None:
            raise erreur("produit_introuvable")
        reponse = fiche(detail, product_id)
        _garder_la_fiche(runtime, product_id, reponse, time.monotonic())
    # Réponse neuve à chaque appel : un script qui la modifie ne touche pas au cache.
    return copy.deepcopy(reponse)


async def _async_regler_quantite(call: ServiceCall) -> None:
    hass = call.hass
    quantite: int = call.data[ATTR_QUANTITE]
    # Bornes vérifiées avant toute requête (et avant même de choisir l'entrée).
    if quantite > MAX_QTY_PER_LINE:
        raise erreur_de_saisie("quantite_trop_grande", quantite=str(quantite), max=str(MAX_QTY_PER_LINE))
    if quantite < 0:
        raise erreur_de_saisie("quantite_negative", quantite=str(quantite))
    entry = _entree(hass, call)
    runtime = entry.runtime_data
    product_id: str = call.data[ATTR_PRODUCT_ID]
    offer_id: str = call.data[ATTR_OFFER_ID]
    # Quantité que l'appelant croyait au panier : contrôlée dans le même passage du verrou, après la relecture du
    # panier par `set_quantity`. Différente → rien d'écrit, `panier_modifie`, panier relu (`relire_panier`).
    attendue: int | None = call.data.get(ATTR_QUANTITE_ACTUELLE)
    seller_id = runtime.store.seller_id if runtime.store else None  # sinon `set_quantity` lit le drive

    def job(client: AuchanClient) -> UpdateResult:
        return set_quantity(client, product_id, offer_id, quantite, seller_id=seller_id, expected=attendue)

    async with ecriture_ha(runtime):
        resultat = await executer(hass, entry, job, echec="echec_panier", relire_panier=True)
        # Panier rendu par l'écriture (ou relu par `set_quantity` s'il n'y avait rien à écrire) : à la fin de
        # l'action, le capteur le montre déjà, sans lecture de plus.
        runtime.cart.async_set_updated_data(resultat.cart)


def _produit_a_envoyer(
    runtime: AuchanRuntime, uid: str, item: dict[str, Any]
) -> tuple[str, str, dict[str, Any] | None]:
    """Produit d'un article sans produit donné : celui du lien s'il est au panier, sinon `produits[0]` en état
    `favori` ; sinon `choix_necessaire` (aucune requête)."""
    # Un article coché est calculé comme s'il était à faire : on envoie ce qu'on proposerait.
    (article,) = calculer([{**item, "status": A_FAIRE}], runtime.cart.data, runtime.favoris, runtime.memoire)
    lien = runtime.memoire.liens.get(uid)
    if article["etat"] == ETAT_PANIER and lien is not None:
        return str(lien["product_id"]), str(lien["offer_id"]), None
    if article["etat"] == ETAT_FAVORI:
        choisi = article["produits"][0]
        return choisi["product_id"], choisi["offer_id"], choisi
    raise erreur_de_saisie("choix_necessaire")


def _souvenir(product_id: str, offer_id: str, choisi: dict[str, Any] | None, line: CartLine | None) -> dict[str, Any]:
    """Ce que la mémoire garde du produit envoyé : nom, marque et vignette du produit proposé, sinon de la ligne."""
    if choisi is not None and choisi.get("product_id") == product_id:
        nom, marque, image = choisi.get("nom"), choisi.get("marque"), choisi.get("image")
    elif line is not None:
        nom, marque, image = line.name, line.brand, vignette(line.image)
    else:
        nom = marque = image = None
    return {"product_id": product_id, "offer_id": offer_id, "nom": nom, "marque": marque, "image": image}


async def _async_envoyer(call: ServiceCall) -> None:
    """Action `envoyer` : produit donné (les deux identifiants), sinon celui que propose « Correspondances »."""
    hass = call.hass
    entry = _entree(hass, call)
    await async_envoyer(hass, entry, call.data[ATTR_UID], call.data.get(ATTR_PRODUCT_ID), call.data.get(ATTR_OFFER_ID))


async def async_envoyer(
    hass: HomeAssistant,
    entry: AuchanConfigEntry,
    uid: str,
    product_id: str | None = None,
    offer_id: str | None = None,
) -> None:
    """Article de la liste de courses → panier (quantité `max(actuelle, 1)`), lien et souvenir, article coché.

    Partagé par l'action `envoyer` et l'envoi automatique (`envoi_auto.py`) ; erreurs traduites (`HomeAssistantError`).
    """
    runtime = entry.runtime_data
    liste: str | None = entry.options.get(OPT_SHOPPING_LIST)
    items = await async_lire_liste(hass, liste) if liste else None
    if items is None:
        raise erreur_de_saisie("liste_indisponible")
    item = next((i for i in items if i.get("uid") == uid), None)
    if item is None:
        raise erreur_de_saisie("article_introuvable")
    libelle = str(item.get("summary") or "")

    envoi: tuple[str, str, dict[str, Any] | None]
    if product_id is not None and offer_id is not None:
        envoi = (
            product_id,
            offer_id,
            next((produit(p, favori=True) for p in runtime.favoris if p.product_id == product_id), None),
        )
    else:
        envoi = _produit_a_envoyer(runtime, uid, item)
    pid, oid, choisi = envoi
    seller_id = runtime.store.seller_id if runtime.store else None

    def job(client: AuchanClient) -> UpdateResult:
        # Quantité cible `max(actuelle, 1)` : absent → 1 ; déjà au panier → rien d'écrit (pas de 2e ligne ni de
        # hausse). L'absence est vérifiée sur le panier relu par `set_quantity`, dans le même passage du verrou.
        try:
            return set_quantity(client, pid, oid, 1, seller_id=seller_id, expected=0)
        except CartChanged:
            cart = client.cart.get()
            return UpdateResult(requested=1, cart=cart, line=cart.line_for(pid))

    async with ecriture_ha(runtime):
        resultat = await executer(hass, entry, job, echec="echec_panier", relire_panier=True)
        async with runtime.suivi_verrou:
            memoire = runtime.memoire
            # État de l'article relu juste avant de cocher : il a pu être coché à la main pendant l'écriture.
            relue = await async_lire_liste(hass, liste)  # type: ignore[arg-type]
            item = next((i for i in relue or [] if i.get("uid") == uid), item)
            fait = item.get("status") == FAIT
            ancien = memoire.liens.get(uid) or {}
            memoire.liens[uid] = {
                "product_id": pid,
                "offer_id": oid,
                "libelle": libelle,
                # Coché par nous maintenant, ou déjà avant ; un article coché à la main le reste (jamais décoché).
                "coche_par_nous": not fait or bool(ancien.get("coche_par_nous")),
            }
            # Jamais de souvenir sous une clé vide (libellé sans mot) : le lien suffit.
            if cle := normalize_label(libelle):
                memoire.souvenirs[cle] = _souvenir(pid, oid, choisi, resultat.cart.line_for(pid))
            memoire.async_save()
            # Panier rendu par l'écriture : à la fin de l'action, capteurs et liste le montrent déjà.
            runtime.cart.async_set_updated_data(resultat.cart)
            if not fait:
                # Refus de la liste : journalisé ; le suivi du panier cochera l'article à la prochaine mise à jour.
                await async_statut(hass, liste, uid, FAIT)  # type: ignore[arg-type]


async def _async_ajouter_favori(call: ServiceCall) -> None:
    """Produit → liste Auchan des favoris (option `liste_favoris`), s'il n'y est pas déjà ; favoris relus ensuite."""
    hass = call.hass
    entry = _entree(hass, call)
    runtime = entry.runtime_data
    favorites = runtime.favorites
    if favorites is None:
        raise erreur_de_saisie("aucune_liste_favoris")
    if favorites.automatique:
        # « Mes produits préférés » : Auchan la tient lui-même (d'après les commandes), rien à y ajouter.
        raise erreur_de_saisie("favoris_automatiques")
    product_id: str = call.data[ATTR_PRODUCT_ID]
    # Déjà dans les favoris lus : rien à envoyer (aucune requête), c'est un succès.
    if any(p.product_id == product_id for p in runtime.favoris):
        return
    list_id = favorites.list_id

    def job(client: AuchanClient) -> None:
        client.lists.add_product(list_id, product_id)

    await executer(hass, entry, job, echec="echec_favori")
    # Une lecture : le champ `favori` des lignes du panier et l'action `rechercher` voient le nouveau favori. Un échec
    # de cette lecture garde les favoris d'avant (le coordinateur le journalise) ; l'ajout, lui, est fait.
    await favorites.async_refresh()


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Enregistre les actions du domaine (une fois, au chargement de l'intégration)."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_RECHERCHER,
        _async_rechercher,
        schema=SCHEMA_RECHERCHER,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DETAIL,
        _async_detail,
        schema=SCHEMA_DETAIL,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, SERVICE_REGLER_QUANTITE, _async_regler_quantite, schema=SCHEMA_REGLER_QUANTITE)
    hass.services.async_register(DOMAIN, SERVICE_ENVOYER, _async_envoyer, schema=SCHEMA_ENVOYER)
    hass.services.async_register(DOMAIN, SERVICE_AJOUTER_FAVORI, _async_ajouter_favori, schema=SCHEMA_AJOUTER_FAVORI)

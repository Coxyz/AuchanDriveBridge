"""Envoi automatique (option `envoi_auto`) : un nouvel article de la liste de courses qui n'a qu'un produit possible
(état `favori` des correspondances) part seul au panier, par le même code que l'action `envoyer` sans produit.

- Base (`memoire.articles_vus`) : sans base, ou pour une autre liste de courses (`liste_articles_vus`), tous les
  articles présents forment la base et rien n'est envoyé. Option désactivée au chargement : base oubliée.
- Ensuite, à chaque changement de la liste de courses, des favoris, et au chargement : un article à faire dont l'uid
  est absent de la base est NOUVEAU, sauf si son libellé normalisé est celui d'un article à faire du passage précédent
  (`libelles_precedents`) : c'est alors le même article ré-identifié (liste resynchronisée), ajouté à la base sans
  envoi ni événement. Les nouveaux sont ajoutés à la base PUIS, s'ils sont en état `favori`, envoyés un par un. Un
  article nouveau en `choix` ou `aucun` est vu une fois pour toutes : il n'est jamais envoyé plus tard.
- Garde-fous : entrée bloquée (DataDome), session perdue ou favoris jamais lus → rien d'envoyé, rien de marqué vu (on
  réessaie au changement suivant). Plus de 5 nouveaux dans un passage → aucun envoyé (avertissement, nombre
  seulement), tous vus, résultat `ignore`. Un échec d'envoi est journalisé (type seulement), l'article reste vu.
- Événement `auchan_drive_envoi_auto` `{uid, libelle, resultat}` (`envoye`, `choix`, `aucun`, `echec`, `ignore`)
  pour chaque article nouveau traité ; aucune donnée du compte.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_state_change_event

from .const import ENVOI_AUTO_MAX_NOUVEAUX, OPT_BLOCKED, OPT_ENVOI_AUTO, OPT_SHOPPING_LIST
from .core.matching import normalize_label
from .correspondances import ETAT_AUCUN, ETAT_CHOIX, ETAT_FAVORI, calculer
from .suivi import A_FAIRE, async_lire_liste

if TYPE_CHECKING:
    from .coordinator import AuchanConfigEntry
    from .memoire import Memoire

_LOGGER = logging.getLogger(__name__)

EVENEMENT = "auchan_drive_envoi_auto"
ENVOYE = "envoye"
ECHEC = "echec"
IGNORE = "ignore"
# La base garde au plus ce nombre d'uid (les plus récents) : elle ne grossit pas indéfiniment.
BASE_MAX = 2000


def _cle(item: dict[str, Any]) -> str:
    """Libellé normalisé d'un article (sans mot utile : le libellé brut en minuscules)."""
    libelle = str(item.get("summary") or "")
    return normalize_label(libelle) or " ".join(libelle.casefold().split())


def _rognee(table: dict[str, str]) -> dict[str, str]:
    """Les `BASE_MAX` uid les plus récents (ordre d'insertion)."""
    return dict(list(table.items())[-BASE_MAX:])


def oublier_la_base(memoire: Memoire) -> bool:
    """Option désactivée (ou sans liste) : base oubliée, pour qu'une réactivation reparte d'une base neuve ; True si
    changé."""
    if (memoire.articles_vus, memoire.liste_articles_vus, memoire.libelles_precedents) == (None, None, None):
        return False
    memoire.articles_vus = memoire.liste_articles_vus = memoire.libelles_precedents = None
    return True


def _disponible(entry: AuchanConfigEntry) -> bool:
    """Envoi possible sans requête refusée : entrée non bloquée, session valide, favoris lus (s'il y a une liste)."""
    runtime = entry.runtime_data
    if entry.options.get(OPT_BLOCKED) or runtime.auth_failed:
        return False
    return runtime.favorites is None or runtime.favorites.data is not None


@callback
def _evenement(hass: HomeAssistant, uid: str, libelle: str, resultat: str) -> None:
    hass.bus.async_fire(EVENEMENT, {"uid": uid, "libelle": libelle, "resultat": resultat})


async def async_traiter(hass: HomeAssistant, entry: AuchanConfigEntry) -> None:
    """Un passage : base posée si besoin, sinon nouveaux articles traités (un passage à la fois)."""
    from .services import async_envoyer

    runtime = entry.runtime_data
    async with runtime.envoi_auto_verrou:
        liste: str | None = entry.options.get(OPT_SHOPPING_LIST)
        if not entry.options.get(OPT_ENVOI_AUTO) or not liste:
            return
        items = await async_lire_liste(hass, liste)
        if items is None:
            return  # liste absente ou indisponible : rien ne change, on réessaiera
        memoire = runtime.memoire
        presents = [i for i in items if i.get("uid")]
        a_faire = sorted({_cle(i) for i in presents if i.get("status") == A_FAIRE})
        if memoire.articles_vus is None or memoire.liste_articles_vus != liste:
            memoire.articles_vus = _rognee({str(i["uid"]): _cle(i) for i in presents})
            memoire.liste_articles_vus = liste
            memoire.libelles_precedents = a_faire
            memoire.async_save()
            return
        vus = memoire.articles_vus
        inconnus = [i for i in presents if str(i["uid"]) not in vus and i.get("status") == A_FAIRE]
        # Uid inconnu, libellé d'un article à faire au passage précédent : le même article ré-identifié (liste
        # resynchronisée), pas un ajout. Sans libellés notés (première fois), tous sont tenus pour ré-identifiés.
        precedents = memoire.libelles_precedents
        nouveaux = [i for i in inconnus if precedents is not None and _cle(i) not in precedents]
        if nouveaux and not _disponible(entry):
            return  # ni marqués vus ni libellés notés : on réessaiera au changement suivant
        if inconnus or precedents != a_faire:
            # Vus d'abord (et écrits) : un article n'est jamais traité deux fois, même si l'envoi échoue.
            memoire.articles_vus = _rognee({**vus, **{str(i["uid"]): _cle(i) for i in inconnus}})
            memoire.libelles_precedents = a_faire
            memoire.async_save()
        if not nouveaux:
            return
        if len(nouveaux) > ENVOI_AUTO_MAX_NOUVEAUX:
            # Trop d'articles d'un coup : synchronisation ou import, pas une dictée. Rien d'envoyé.
            _LOGGER.warning("Envoi automatique : %s articles nouveaux d'un coup, aucun envoyé", len(nouveaux))
            for item in nouveaux:
                _evenement(hass, str(item["uid"]), str(item.get("summary") or ""), IGNORE)
            return
        etats = {a["uid"]: a["etat"] for a in calculer(nouveaux, runtime.cart.data, runtime.favoris, memoire)}

        for item in nouveaux:
            uid = str(item["uid"])
            libelle = str(item.get("summary") or "")
            etat = etats.get(uid, ETAT_AUCUN)
            if etat in (ETAT_CHOIX, ETAT_AUCUN):
                _evenement(hass, uid, libelle, etat)
                continue
            if etat != ETAT_FAVORI:
                continue  # déjà lié et au panier : rien à faire
            resultat = ENVOYE
            if not _disponible(entry):
                resultat = ECHEC  # bloqué ou session perdue en cours de route : aucune requête
            else:
                try:
                    await async_envoyer(hass, entry, uid)
                except HomeAssistantError as err:
                    _LOGGER.warning("Envoi automatique impossible (%s)", type(err).__name__)
                    resultat = ECHEC
            _evenement(hass, uid, libelle, resultat)


@callback
def async_suivre_envoi_auto(hass: HomeAssistant, entry: AuchanConfigEntry) -> Callable[[], None]:
    """Écoute la liste de courses et les favoris, lance un premier passage ; renvoie de quoi tout arrêter."""
    liste: str = entry.options[OPT_SHOPPING_LIST]
    runtime = entry.runtime_data

    @callback
    def planifier(*_: Any) -> None:
        entry.async_create_background_task(
            hass, async_traiter(hass, entry), "auchan_drive_envoi_auto", eager_start=False
        )

    @callback
    def sur_changement_de_liste(event: Event[EventStateChangedData]) -> None:
        planifier()

    arrets = [async_track_state_change_event(hass, [liste], sur_changement_de_liste)]
    if runtime.favorites is not None:
        arrets.append(runtime.favorites.async_add_listener(planifier))
    planifier()

    @callback
    def arreter() -> None:
        for arret in arrets:
            arret()

    return arreter

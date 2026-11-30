"""Actions du domaine : `auchan_drive.rechercher` (réponse seule) et `auchan_drive.regler_quantite`.

Enregistrées une fois pour le domaine (`async_setup`) ; chacune vise l'entrée chargée, ou celle de `config_entry_id`
s'il y a plusieurs comptes. Toute requête passe par `run()` (verrou, rythme, blocage DataDome, session), et les
erreurs sont traduites par le même code que la liste « Panier Auchan » (`errors.executer`).
"""

from __future__ import annotations

import time
import unicodedata
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, SEARCH_CACHE_TTL, SEARCH_MAX_PER_WINDOW, SEARCH_MAX_RESULTS, SEARCH_WINDOW
from .core.cart_service import set_quantity
from .core.limits import MAX_QTY_PER_LINE
from .errors import erreur, erreur_de_saisie, executer, verifier_disponible
from .formats import prix, vignette

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import AuchanConfigEntry, AuchanRuntime
    from .core.client import AuchanClient
    from .core.models import Product, UpdateResult

SERVICE_RECHERCHER = "rechercher"
SERVICE_REGLER_QUANTITE = "regler_quantite"

CONF_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_TEXTE = "texte"
ATTR_PRODUCT_ID = "product_id"
ATTR_OFFER_ID = "offer_id"
ATTR_QUANTITE = "quantite"
ATTR_QUANTITE_ACTUELLE = "quantite_actuelle"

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


def normaliser(texte: str) -> str:
    """Clé du cache : minuscules, sans accents, espaces réduits (« Lait  Demi-Écrémé » = « lait demi-ecreme »)."""
    decompose = unicodedata.normalize("NFKD", texte.casefold())
    sans_accents = "".join(c for c in decompose if not unicodedata.combining(c))
    return " ".join(sans_accents.split())


def _produit(product: Product) -> dict[str, Any]:
    return {
        "product_id": product.product_id,
        "offer_id": product.offer_id,
        "reference": product.reference,
        "nom": product.name,
        "marque": product.brand,
        "conditionnement": product.packaging,
        "prix": prix(product.price),
        "prix_mesure": product.unit_price,  # prix au kilo ou au litre, tel qu'affiché (« 1,14€ / l »)
        # Sans offre, le produit ne peut pas entrer au panier (`regler_quantite` exige `offer_id`).
        "disponible": product.available and product.offer_id is not None,
        "image": vignette(product.image),
    }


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


def _copie(reponse: dict[str, Any]) -> dict[str, Any]:
    """Copie de la réponse : un script qui la modifie ne touche pas au cache."""
    return {"produits": [dict(produit) for produit in reponse["produits"]]}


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
        reponse = {"produits": [_produit(p) for p in produits[:SEARCH_MAX_RESULTS]]}
        maintenant = time.monotonic()
        # Entrées périmées retirées à chaque ajout : le cache ne grossit pas indéfiniment.
        for ancienne in [k for k in runtime.recherches if _depuis_le_cache(runtime, k, maintenant) is None]:
            del runtime.recherches[ancienne]
        runtime.recherches[cle] = (maintenant, reponse)
    return _copie(reponse)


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

    resultat = await executer(hass, entry, job, echec="echec_panier", relire_panier=True)
    # Panier rendu par l'écriture (ou relu par `set_quantity` s'il n'y avait rien à écrire) : à la fin de l'action,
    # le capteur le montre déjà, sans lecture de plus.
    runtime.cart.async_set_updated_data(resultat.cart)


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Enregistre les deux actions du domaine (une fois, au chargement de l'intégration)."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_RECHERCHER,
        _async_rechercher,
        schema=SCHEMA_RECHERCHER,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, SERVICE_REGLER_QUANTITE, _async_regler_quantite, schema=SCHEMA_REGLER_QUANTITE)

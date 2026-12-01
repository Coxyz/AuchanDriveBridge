"""Actions `auchan_drive.rechercher` et `auchan_drive.regler_quantite`.

La recherche passe par le faux client (`catalog.search`) ; l'écriture (`core.cart_service.set_quantity`) est remplacée
par un faux qui passe par le faux client (compteur de requêtes, erreurs à lever) et note ses arguments.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.auchan_drive.const import DOMAIN, OPT_FAVORITES_LIST
from custom_components.auchan_drive.core.cart_service import current_quantity
from custom_components.auchan_drive.core.errors import (
    ApiError,
    CartChanged,
    DataDomeChallenge,
    NetworkError,
    NoStoreSelected,
    NotAuthenticated,
)
from custom_components.auchan_drive.core.models import Money, Product, UpdateResult
from custom_components.auchan_drive.core.parsing import parse_cart, parse_search
from custom_components.auchan_drive.core.parsing.lists import parse_list_products

from .test_coordinator import URL_SECRETE, _charge, _charge_ok, _entree, _flux_reauth

FIXTURES = Path(__file__).parent.parent / "fixtures"
SERVICES = "custom_components.auchan_drive.services"

VITAVIE_PRODUIT = "fe940762-4d98-46f6-b193-b7e7dd6ba000"
VITAVIE_OFFRE = "03de7d5c-e479-5b05-8e60-2f4035b2636a"
NOUVEAU_PRODUIT = "11111111-2222-3333-4444-555555555555"
NOUVELLE_OFFRE = "66666666-7777-8888-9999-000000000000"


@pytest.fixture
def panier(auchan):
    auchan.results["cart"] = parse_cart(json.loads((FIXTURES / "cart.json").read_text(encoding="utf-8")))
    return auchan.results["cart"]


@pytest.fixture
def resultats(auchan):
    auchan.results["search"] = parse_search((FIXTURES / "search_lait.html").read_text(encoding="utf-8"))
    return auchan.results["search"]


@pytest.fixture
def ecritures(auchan):
    """Faux `set_quantity` : une « requête » du faux client ; quantité CIBLE de la ligne (ajoutée si absente).

    Comme le vrai : quantité attendue différente de celle du panier → `CartChanged`, rien d'écrit ; le panier écrit
    est rendu dans un `UpdateResult` (copie : la suite du test peut changer le panier du faux client).
    """
    appels: list[tuple[str, str, int, str | None]] = []

    def faux_set_quantity(client, product_id, offer_id, quantity, *, seller_id=None, expected=None):
        auchan.call("set_quantity", client.transport)
        cart = auchan.results["cart"]
        auchan.kwargs["attendue"] = expected
        if expected is not None and current_quantity(cart.line_for(product_id)) != expected:
            raise CartChanged
        appels.append((product_id, offer_id, quantity, seller_id))
        if cart.line_for(product_id) is None:
            modele = cart.lines[0]
            cart.lines.append(
                replace(modele, line_id="nouvelle-ligne", product_id=product_id, offer_id=offer_id, name="Nouveau")
            )
        lignes = [
            replace(line, desired=quantity, actual=quantity) if line.product_id == product_id else line
            for line in cart.lines
        ]
        cart.lines = [line for line in lignes if line.desired > 0]
        ecrit = replace(cart, lines=list(cart.lines))
        return UpdateResult(requested=quantity, cart=ecrit, line=ecrit.line_for(product_id))

    with patch(f"{SERVICES}.set_quantity", side_effect=faux_set_quantity):
        yield appels


async def _rechercher(hass: HomeAssistant, texte: str, **donnees) -> dict:
    return await hass.services.async_call(
        DOMAIN, "rechercher", {"texte": texte, **donnees}, blocking=True, return_response=True
    )


async def _regler(hass: HomeAssistant, product_id: str, offer_id: str, quantite, **donnees) -> None:
    await hass.services.async_call(
        DOMAIN,
        "regler_quantite",
        {"product_id": product_id, "offer_id": offer_id, "quantite": quantite, **donnees},
        blocking=True,
    )


def _lignes(hass: HomeAssistant, entry) -> list[dict]:
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_articles_panier")
    return hass.states.get(entity_id).attributes["lignes"]


# --- traductions ---------------------------------------------------------------------------------------------------


CLES_DES_ACTIONS = {
    "bloque",
    "session_expiree",
    "echec_recherche",
    "echec_panier",
    "article_indisponible",
    "quantite_max_auchan",
    "aucun_drive",
    "quantite_trop_grande",
    "quantite_negative",
    "aucune_entree",
    "plusieurs_entrees",
    "entree_introuvable",
    "panier_modifie",
    "trop_de_recherches",
}


@pytest.mark.parametrize("fichier", ["strings.json", "translations/fr.json", "translations/en.json"])
def test_traductions_des_actions(fichier):
    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    traductions = json.loads((racine / fichier).read_text(encoding="utf-8"))

    assert CLES_DES_ACTIONS <= set(traductions["exceptions"])
    services = traductions["services"]
    assert set(services["rechercher"]["fields"]) == {"config_entry_id", "texte"}
    assert set(services["regler_quantite"]["fields"]) == {
        "config_entry_id",
        "product_id",
        "offer_id",
        "quantite",
        "quantite_actuelle",
    }


def test_services_yaml():
    from homeassistant.util.yaml import load_yaml

    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    descriptions = load_yaml(racine / "services.yaml")

    champs = descriptions["regler_quantite"]["fields"]
    assert set(champs) == {"config_entry_id", "product_id", "offer_id", "quantite", "quantite_actuelle"}
    assert champs["quantite"]["selector"]["number"]["max"] == 12
    assert champs["quantite_actuelle"]["selector"]["number"]["max"] == 99
    assert not champs["quantite_actuelle"].get("required", False)
    assert set(descriptions["rechercher"]["fields"]) == {"config_entry_id", "texte"}


# --- rechercher -----------------------------------------------------------------------------------------------------


async def test_actions_enregistrees(hass: HomeAssistant, auchan):
    await _charge_ok(hass, auchan)

    assert hass.services.has_service(DOMAIN, "rechercher")
    assert hass.services.has_service(DOMAIN, "regler_quantite")


async def test_rechercher_forme_de_la_reponse(hass: HomeAssistant, auchan, resultats):
    await _charge_ok(hass, auchan)

    reponse = await _rechercher(hass, "  lait  ")

    assert auchan.args["search"] == ("lait",)  # texte nettoyé
    produits = reponse["produits"]
    assert len(produits) == 10  # 42 vignettes sur la page : les 10 premières, dans l'ordre du site
    assert [p["product_id"] for p in produits] == [p.product_id for p in resultats[:10]]
    assert produits[0] == {
        "product_id": VITAVIE_PRODUIT,
        "offer_id": VITAVIE_OFFRE,
        "reference": "C1815434",
        "nom": "Vita'Vie Lait 12 vitamines",
        "marque": "LACTEL",
        "conditionnement": "6x1l",
        "prix": 6.81,
        "prix_mesure": "1,14€ / l",
        "disponible": True,
        "image": "https://cdn.auchan.fr/media/S010000000413VVPRIMARY_0x0/B2CD/?width=160&format=jpg",
        "favori": False,  # sans liste de favoris réglée
    }


async def test_rechercher_garde_les_indisponibles(hass: HomeAssistant, auchan):
    auchan.results["search"] = [
        Product("p1", "o1", "s", "Lait cru", None, None, None, None, False, 0, None, None, None),
        Product("p2", None, "s", "Lait bio", "BIO", "1l", Money(129), "1,29€ / l", True, 3, "C1", None, None),
    ]
    await _charge_ok(hass, auchan)

    produits = (await _rechercher(hass, "lait"))["produits"]

    assert produits[0] == {
        "product_id": "p1",
        "offer_id": "o1",
        "reference": None,
        "nom": "Lait cru",
        "marque": None,
        "conditionnement": None,
        "prix": None,
        "prix_mesure": None,
        "disponible": False,
        "image": None,
        "favori": False,
    }
    assert produits[1]["prix"] == 1.29
    assert produits[1]["offer_id"] is None
    # Disponible chez Auchan, mais sans offre : impossible à ajouter au panier, donc « indisponible ».
    assert produits[1]["disponible"] is False


async def test_rechercher_aucun_produit(hass: HomeAssistant, auchan):
    await _charge_ok(hass, auchan)

    assert await _rechercher(hass, "introuvable") == {"produits": []}


async def test_rechercher_cache_10_minutes(hass: HomeAssistant, auchan, resultats):
    await _charge_ok(hass, auchan)
    maintenant = [1000.0]

    with patch(f"{SERVICES}.time.monotonic", side_effect=lambda: maintenant[0]):
        premiere = await _rechercher(hass, "Lait  demi-écrémé")
        recherches = auchan.calls.count("search")

        # Même texte normalisé (casse, accents, espaces) : réponse du cache, aucune requête.
        maintenant[0] += 599
        assert await _rechercher(hass, "lait demi-ecreme") == premiere
        assert auchan.calls.count("search") == recherches

        # Au-delà de 10 minutes : Auchan est relu.
        maintenant[0] += 2
        await _rechercher(hass, "lait demi-ecreme")
        assert auchan.calls.count("search") == recherches + 1


async def test_rechercher_cache_vide_au_dechargement(hass: HomeAssistant, auchan, resultats):
    entry = await _charge_ok(hass, auchan)
    await _rechercher(hass, "lait")
    assert entry.runtime_data.recherches

    runtime = entry.runtime_data
    assert await hass.config_entries.async_unload(entry.entry_id)

    assert runtime.recherches == {}


@pytest.mark.parametrize("texte", ["l", "   l   ", "x" * 101])
async def test_rechercher_texte_hors_limites(hass: HomeAssistant, auchan, texte):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(vol.Invalid):
        await _rechercher(hass, texte)

    assert auchan.calls == avant


async def test_rechercher_bloque(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "blocked": "2026-11-30T00:00:00+00:00"})
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await _rechercher(hass, "lait")

    assert info.value.translation_domain == DOMAIN
    assert info.value.translation_key == "bloque"
    assert auchan.calls == avant  # aucune requête


async def test_rechercher_bloque_meme_en_cache(hass: HomeAssistant, auchan, resultats):
    entry = await _charge_ok(hass, auchan)
    await _rechercher(hass, "lait")  # réponse en cache
    hass.config_entries.async_update_entry(entry, options={**entry.options, "blocked": "2026-11-30T00:00:00+00:00"})
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await _rechercher(hass, "lait")

    assert info.value.translation_key == "bloque"
    assert auchan.calls == avant


async def test_rechercher_session_perdue_meme_en_cache(hass: HomeAssistant, auchan, resultats):
    entry = await _charge_ok(hass, auchan)
    await _rechercher(hass, "lait")  # réponse en cache
    entry.runtime_data.auth_failed = True
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await _rechercher(hass, "lait")
    await hass.async_block_till_done()

    assert info.value.translation_key == "session_expiree"
    assert _flux_reauth(hass, entry)  # ré-authentification lancée
    assert auchan.calls == avant


async def test_rechercher_datadome_bloque_l_entree(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["search"] = DataDomeChallenge(403, URL_SECRETE)

    with pytest.raises(HomeAssistantError) as info:
        await _rechercher(hass, "lait")

    assert info.value.translation_key == "bloque"
    assert entry.options["blocked"]
    assert URL_SECRETE not in str(info.value)


async def test_rechercher_session_expiree(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["search"] = NotAuthenticated("session")

    with pytest.raises(HomeAssistantError) as info:
        await _rechercher(hass, "lait")
    await hass.async_block_till_done()

    assert info.value.translation_key == "session_expiree"
    assert _flux_reauth(hass, entry)  # ré-authentification lancée

    # Ensuite, plus aucune requête : refus immédiat.
    avant = list(auchan.calls)
    with pytest.raises(HomeAssistantError) as info:
        await _rechercher(hass, "pain")
    assert info.value.translation_key == "session_expiree"
    assert auchan.calls == avant


async def test_rechercher_erreur_reseau(hass: HomeAssistant, auchan):
    await _charge_ok(hass, auchan)
    auchan.errors["search"] = NetworkError("réseau")

    with pytest.raises(HomeAssistantError) as info:
        await _rechercher(hass, "lait")

    assert info.value.translation_key == "echec_recherche"


async def test_rechercher_echec_non_mis_en_cache(hass: HomeAssistant, auchan, resultats):
    await _charge_ok(hass, auchan)
    auchan.errors_once["search"] = NetworkError("réseau")

    with pytest.raises(HomeAssistantError):
        await _rechercher(hass, "lait")
    assert len((await _rechercher(hass, "lait"))["produits"]) == 10


# --- regler_quantite ------------------------------------------------------------------------------------------------


async def test_regler_quantite_ajoute_sans_relecture(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    await _regler(hass, NOUVEAU_PRODUIT, NOUVELLE_OFFRE, 2)

    # Vendeur lu au chargement : `set_quantity` n'a pas à relire le drive.
    assert ecritures == [(NOUVEAU_PRODUIT, NOUVELLE_OFFRE, 2, "vendeur")]
    # Le panier rendu par l'écriture met le capteur à jour : aucune lecture de plus.
    assert auchan.calls == [*avant, "set_quantity"]
    lignes = _lignes(hass, entry)
    assert [(ligne["product_id"], ligne["quantite"]) for ligne in lignes][-1] == (NOUVEAU_PRODUIT, 2)


async def test_regler_quantite_produit_deja_present(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)

    # « + » sur un produit déjà au panier : quantité cible 2, jamais une seconde ligne ni un retour à 1.
    await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 2)
    await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 2)  # double appui : même cible, même résultat

    assert ecritures == [(VITAVIE_PRODUIT, VITAVIE_OFFRE, 2, "vendeur")] * 2
    lignes = [ligne for ligne in _lignes(hass, entry) if ligne["product_id"] == VITAVIE_PRODUIT]
    assert len(lignes) == 1
    assert lignes[0]["quantite"] == 2


async def test_regler_quantite_zero_retire(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)

    await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 0)

    assert ecritures == [(VITAVIE_PRODUIT, VITAVIE_OFFRE, 0, "vendeur")]
    assert VITAVIE_PRODUIT not in [ligne["product_id"] for ligne in _lignes(hass, entry)]


async def test_regler_quantite_vendeur_inconnu(hass: HomeAssistant, auchan, panier, ecritures):
    auchan.results["store"] = None
    await _charge_ok(hass, auchan)

    await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 3)

    assert ecritures[0][3] is None  # `set_quantity` lira le drive lui-même


@pytest.mark.parametrize(
    ("quantite", "cle"),
    [(13, "quantite_trop_grande"), (99, "quantite_trop_grande"), (-1, "quantite_negative")],
)
async def test_regler_quantite_hors_limites(hass: HomeAssistant, auchan, panier, ecritures, quantite, cle):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as info:
        await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, quantite)

    assert info.value.translation_domain == DOMAIN
    assert info.value.translation_key == cle
    assert ecritures == []
    assert auchan.calls == avant  # aucune requête


@pytest.mark.parametrize(
    ("product_id", "offer_id", "quantite"),
    [
        ("../cart", VITAVIE_OFFRE, 1),
        (VITAVIE_PRODUIT, "a b", 1),
        ("", VITAVIE_OFFRE, 1),
        (VITAVIE_PRODUIT, VITAVIE_OFFRE, "deux"),
    ],
)
async def test_regler_quantite_parametres_invalides(
    hass: HomeAssistant, auchan, panier, ecritures, product_id, offer_id, quantite
):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(vol.Invalid):
        await _regler(hass, product_id, offer_id, quantite)

    assert ecritures == []
    assert auchan.calls == avant


@pytest.mark.parametrize(
    ("erreur", "cle"),
    [
        (NetworkError("réseau"), "echec_panier"),
        (DataDomeChallenge(403, URL_SECRETE), "bloque"),
        (NotAuthenticated("session"), "session_expiree"),
        (ApiError(400, "/cart/update", '{"code":"99001"}'), "article_indisponible"),
        (ApiError(400, "/cart/update", '{"code":"99006"}'), "quantite_max_auchan"),
        (NoStoreSelected(), "aucun_drive"),
    ],
)
async def test_regler_quantite_erreur_traduite(hass: HomeAssistant, auchan, panier, ecritures, erreur, cle):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["set_quantity"] = erreur

    with pytest.raises(HomeAssistantError) as info:
        await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 2)
    await hass.async_block_till_done()

    assert info.value.translation_domain == DOMAIN
    assert info.value.translation_key == cle
    assert URL_SECRETE not in str(info.value)
    assert bool(_flux_reauth(hass, entry)) is (cle == "session_expiree")


# --- choix de l'entrée ----------------------------------------------------------------------------------------------


async def test_aucune_entree_chargee(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    assert await hass.config_entries.async_unload(entry.entry_id)

    with pytest.raises(ServiceValidationError) as info:
        await _rechercher(hass, "lait")

    assert info.value.translation_key == "aucune_entree"


async def test_plusieurs_entrees_sans_identifiant(hass: HomeAssistant, auchan, resultats):
    await _charge_ok(hass, auchan)
    seconde = _entree(hass)
    hass.config_entries.async_update_entry(seconde, unique_id="fedcba9876543210")
    seconde_id = seconde.entry_id
    await _charge(hass, seconde)
    assert seconde.state is config_entries.ConfigEntryState.LOADED
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as info:
        await _rechercher(hass, "lait")
    assert info.value.translation_key == "plusieurs_entrees"
    assert auchan.calls == avant

    # Avec `config_entry_id` : l'entrée choisie répond.
    reponse = await _rechercher(hass, "lait", config_entry_id=seconde_id)
    assert len(reponse["produits"]) == 10


async def test_entree_inconnue(hass: HomeAssistant, auchan):
    await _charge_ok(hass, auchan)

    with pytest.raises(ServiceValidationError) as info:
        await _rechercher(hass, "lait", config_entry_id="inconnue")

    assert info.value.translation_key == "entree_introuvable"


# --- quantité attendue (« + » et « Ajouter » de la carte) -----------------------------------------------------------


async def test_regler_quantite_actuelle_egale_ecrit(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)

    await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 2, quantite_actuelle=1)

    assert auchan.kwargs["attendue"] == 1  # transmise à `set_quantity`, contrôlée sous le verrou
    assert ecritures == [(VITAVIE_PRODUIT, VITAVIE_OFFRE, 2, "vendeur")]
    lignes = [ligne for ligne in _lignes(hass, entry) if ligne["product_id"] == VITAVIE_PRODUIT]
    assert lignes[0]["quantite"] == 2


async def test_regler_quantite_sans_quantite_actuelle(hass: HomeAssistant, auchan, panier, ecritures):
    await _charge_ok(hass, auchan)

    await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 2)

    assert auchan.kwargs["attendue"] is None  # champ facultatif : aucun contrôle


async def test_regler_quantite_panier_modifie_ailleurs(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    # Le panier a changé dans l'appli : 3 au lieu du 1 que la carte croit encore.
    panier.lines[0] = replace(panier.lines[0], desired=3, actual=3)
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 2, quantite_actuelle=1)

    assert info.value.translation_domain == DOMAIN
    assert info.value.translation_key == "panier_modifie"
    assert ecritures == []  # rien d'écrit
    assert auchan.calls == [*avant, "set_quantity", "cart"]  # puis le panier relu : la carte se met à jour
    lignes = [ligne for ligne in _lignes(hass, entry) if ligne["product_id"] == VITAVIE_PRODUIT]
    assert lignes[0]["quantite"] == 3


@pytest.mark.parametrize("actuelle", [-1, 100, "deux"])
async def test_regler_quantite_actuelle_hors_limites(hass: HomeAssistant, auchan, panier, ecritures, actuelle):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(vol.Invalid):
        await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 1, quantite_actuelle=actuelle)

    assert ecritures == []
    assert auchan.calls == avant


async def test_regler_quantite_actuelle_au_dela_de_12_acceptee(hass: HomeAssistant, auchan, panier, ecritures):
    # Une ligne montée à 15 dans l'appli : la carte peut la baisser à 12 en disant qu'elle en voyait 15.
    panier.lines[0] = replace(panier.lines[0], desired=15, actual=15)
    await _charge_ok(hass, auchan)

    await _regler(hass, VITAVIE_PRODUIT, VITAVIE_OFFRE, 12, quantite_actuelle=15)

    assert ecritures == [(VITAVIE_PRODUIT, VITAVIE_OFFRE, 12, "vendeur")]


# --- rythme des recherches ------------------------------------------------------------------------------------------


async def test_rechercher_au_plus_6_par_minute(hass: HomeAssistant, auchan, resultats):
    await _charge_ok(hass, auchan)
    maintenant = [1000.0]

    with patch(f"{SERVICES}.time.monotonic", side_effect=lambda: maintenant[0]):
        for i in range(6):
            await _rechercher(hass, f"produit {i}")
            maintenant[0] += 5
        recherches = auchan.calls.count("search")
        assert recherches == 6

        # Une réponse en cache ne compte pas, et reste servie.
        assert len((await _rechercher(hass, "produit 0"))["produits"]) == 10

        # Septième recherche réelle dans la minute : refusée, sans requête.
        avant = list(auchan.calls)
        with pytest.raises(HomeAssistantError) as info:
            await _rechercher(hass, "produit 7")
        assert info.value.translation_domain == DOMAIN
        assert info.value.translation_key == "trop_de_recherches"
        assert auchan.calls == avant

        # Une minute après la première : de nouveau permise.
        maintenant[0] = 1000.0 + 60
        await _rechercher(hass, "produit 7")
        assert auchan.calls.count("search") == recherches + 1


async def test_rechercher_limite_par_entree(hass: HomeAssistant, auchan, resultats):
    await _charge_ok(hass, auchan)
    seconde = _entree(hass)
    hass.config_entries.async_update_entry(seconde, unique_id="fedcba9876543210")
    await _charge(hass, seconde)
    premiere_id = next(e.entry_id for e in hass.config_entries.async_entries(DOMAIN) if e is not seconde)

    with patch(f"{SERVICES}.time.monotonic", return_value=1000.0):
        for i in range(6):
            await _rechercher(hass, f"produit {i}", config_entry_id=premiere_id)
        # L'autre compte a son propre compte de recherches.
        await _rechercher(hass, "produit 7", config_entry_id=seconde.entry_id)


# --- favoris en tête ------------------------------------------------------------------------------------------------

FAVORIS = "00000000-0000-4000-8000-000000000001"
LAIT_FAVORI = "eaa42e9f-3dd0-43be-89ad-2f0895517f20"  # dans les favoris ET dans les résultats du site (10e)


@pytest.fixture
def favoris(auchan):
    auchan.results["list_products"] = parse_list_products((FIXTURES / "list_favoris.html").read_text(encoding="utf-8"))
    return auchan.results["list_products"]


async def _charge_avec_favoris(hass: HomeAssistant):
    entry = _entree(hass, options={OPT_FAVORITES_LIST: FAVORIS})
    await _charge(hass, entry)
    assert entry.state is config_entries.ConfigEntryState.LOADED
    return entry


async def test_rechercher_favoris_en_tete(hass: HomeAssistant, auchan, resultats, favoris):
    await _charge_avec_favoris(hass)

    produits = (await _rechercher(hass, "lait"))["produits"]

    assert produits[0]["product_id"] == LAIT_FAVORI
    assert produits[0]["favori"] is True
    assert produits[0]["nom"] == "CULTIVONS LE BON Lait demi-écrémé UHT"
    assert all(p["favori"] is False for p in produits[1:])
    # Puis les résultats du site, dans leur ordre, sans le favori déjà montré ; 10 au plus.
    ids = [p["product_id"] for p in produits]
    assert len(ids) == len(set(ids)) == 10
    assert ids[1:] == [p.product_id for p in resultats[:10] if p.product_id != LAIT_FAVORI][:9]
    # Mêmes champs qu'avant, plus `favori`.
    assert (
        set(produits[0])
        == set(produits[1])
        == {
            "product_id",
            "offer_id",
            "reference",
            "nom",
            "marque",
            "conditionnement",
            "prix",
            "prix_mesure",
            "disponible",
            "image",
            "favori",
        }
    )


async def test_rechercher_favoris_sans_requete_de_plus(hass: HomeAssistant, auchan, resultats, favoris):
    await _charge_avec_favoris(hass)
    avant = list(auchan.calls)
    maintenant = [1000.0]

    with patch(f"{SERVICES}.time.monotonic", side_effect=lambda: maintenant[0]):
        premiere = await _rechercher(hass, "lait")
        maintenant[0] += 10
        seconde = await _rechercher(hass, "Lait")  # du cache : favoris toujours en tête

    assert auchan.calls == [*avant, "search"]  # une seule recherche, aucune lecture des favoris
    assert seconde == premiere
    assert seconde["produits"][0]["favori"] is True


async def test_rechercher_favoris_a_jour_avec_le_cache(hass: HomeAssistant, auchan, resultats, favoris):
    entry = await _charge_avec_favoris(hass)
    await _rechercher(hass, "lait")

    entry.runtime_data.favorites.async_set_updated_data([])
    produits = (await _rechercher(hass, "lait"))["produits"]

    assert not any(p["favori"] for p in produits)
    assert produits[9]["product_id"] == LAIT_FAVORI  # de nouveau à sa place dans les résultats du site


async def test_rechercher_favori_hors_resultats_du_site(hass: HomeAssistant, auchan, favoris):
    await _charge_avec_favoris(hass)

    produits = (await _rechercher(hass, "beurre"))["produits"]  # le site ne renvoie rien

    assert [(p["nom"], p["favori"]) for p in produits] == [("Beurre de Normandie doux", True)]

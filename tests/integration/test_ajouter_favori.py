"""Action `auchan_drive.ajouter_favori` (produit → liste Auchan des favoris) et champ `favori` des lignes du panier.

Auchan est le faux client des tests des coordinateurs (compteur de requêtes) : `list_add` est l'ajout à la liste,
`list_products` la lecture des favoris.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.auchan_drive.const import DOMAIN, OPT_FAVORITES_LIST
from custom_components.auchan_drive.core.errors import ApiError, DataDomeChallenge, NotAuthenticated
from custom_components.auchan_drive.core.parsing import parse_cart
from custom_components.auchan_drive.core.parsing.lists import parse_list_products

from .test_coordinator import URL_SECRETE, _charge, _charge_ok, _entree, _flux_reauth

FIXTURES = Path(__file__).parent.parent / "fixtures"
FAVORIS = "00000000-0000-4000-8000-000000000001"
VITAVIE_PRODUIT = "fe940762-4d98-46f6-b193-b7e7dd6ba000"  # 1re ligne du panier (cart.json)
VITAVIE_OFFRE = "03de7d5c-e479-5b05-8e60-2f4035b2636a"
LAIT_UHT_PRODUIT = "2195be55-0125-4266-9da4-360388afa760"  # 2e ligne du panier
BAGUETTE = "1e52de00-1231-4544-833c-d06a5c88f64c"  # dans les favoris (list_favoris.html), hors du panier
CHAMPS_DES_LIGNES = {
    "line_id",
    "product_id",
    "offer_id",
    "nom",
    "marque",
    "conditionnement",
    "quantite",
    "quantite_disponible",
    "prix_unitaire",
    "prix_total",
    "image",
}


def _favoris() -> list:
    return parse_list_products((FIXTURES / "list_favoris.html").read_text(encoding="utf-8"))


def _favoris_avec_vitavie() -> list:
    favoris = _favoris()
    return [*favoris, replace(favoris[0], product_id=VITAVIE_PRODUIT, offer_id=VITAVIE_OFFRE, name="Vita'Vie")]


@pytest.fixture
def panier(auchan):
    auchan.results["cart"] = parse_cart(json.loads((FIXTURES / "cart.json").read_text(encoding="utf-8")))
    return auchan.results["cart"]


async def _charge_avec_favoris(hass: HomeAssistant, auchan, favoris=None):
    auchan.results["list_products"] = _favoris() if favoris is None else favoris
    entry = _entree(hass, options={OPT_FAVORITES_LIST: FAVORIS})
    await _charge(hass, entry)
    assert entry.state is config_entries.ConfigEntryState.LOADED
    return entry


async def _ajouter_favori(hass: HomeAssistant, product_id: str, **donnees) -> None:
    await hass.services.async_call(DOMAIN, "ajouter_favori", {"product_id": product_id, **donnees}, blocking=True)
    await hass.async_block_till_done()


def _lignes(hass: HomeAssistant, entry) -> list[dict]:
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_articles_panier")
    return hass.states.get(entity_id).attributes["lignes"]


# --- description de l'action ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("fichier", ["strings.json", "translations/fr.json", "translations/en.json"])
def test_traductions_de_ajouter_favori(fichier):
    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    traductions = json.loads((racine / fichier).read_text(encoding="utf-8"))

    assert {"aucune_liste_favoris", "echec_favori"} <= set(traductions["exceptions"])
    assert set(traductions["services"]["ajouter_favori"]["fields"]) == {"config_entry_id", "product_id"}


def test_services_yaml_ajouter_favori():
    from homeassistant.util.yaml import load_yaml

    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    champs = load_yaml(racine / "services.yaml")["ajouter_favori"]["fields"]

    assert set(champs) == {"config_entry_id", "product_id"}
    assert champs["product_id"]["required"] is True


# --- action ---------------------------------------------------------------------------------------------------------


async def test_sans_liste_de_favoris_erreur_sans_requete(hass: HomeAssistant, auchan):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as info:
        await _ajouter_favori(hass, VITAVIE_PRODUIT)

    assert info.value.translation_key == "aucune_liste_favoris"
    assert auchan.calls == avant


async def test_produit_deja_favori_aucune_requete(hass: HomeAssistant, auchan):
    await _charge_avec_favoris(hass, auchan)
    avant = list(auchan.calls)

    await _ajouter_favori(hass, BAGUETTE)

    assert auchan.calls == avant


async def test_ajout_puis_relecture_des_favoris(hass: HomeAssistant, auchan, panier):
    entry = await _charge_avec_favoris(hass, auchan)
    assert _lignes(hass, entry)[0]["favori"] is False
    avant = list(auchan.calls)
    auchan.results["list_products"] = _favoris_avec_vitavie()  # ce que la relecture trouvera

    await _ajouter_favori(hass, VITAVIE_PRODUIT)

    assert auchan.calls == [*avant, "list_add", "list_products"]  # l'ajout, puis une seule lecture des favoris
    assert auchan.args["list_add"] == (FAVORIS, VITAVIE_PRODUIT)
    assert VITAVIE_PRODUIT in {p.product_id for p in entry.runtime_data.favoris}
    assert [ligne["favori"] for ligne in _lignes(hass, entry)] == [True, False]


async def test_ajout_session_perdue_reauth(hass: HomeAssistant, auchan):
    entry = await _charge_avec_favoris(hass, auchan)
    auchan.errors["list_add"] = NotAuthenticated("session")

    with pytest.raises(HomeAssistantError) as info:
        await _ajouter_favori(hass, VITAVIE_PRODUIT)
    await hass.async_block_till_done()

    assert info.value.translation_key == "session_expiree"
    assert _flux_reauth(hass, entry)
    assert "list_products" not in auchan.calls[auchan.calls.index("list_add") :]  # pas de relecture


async def test_ajout_refuse_par_auchan(hass: HomeAssistant, auchan):
    await _charge_avec_favoris(hass, auchan)
    auchan.errors["list_add"] = ApiError(500, "/wishlist/ajax/list-add-item/", "<html>erreur</html>")

    with pytest.raises(HomeAssistantError) as info:
        await _ajouter_favori(hass, VITAVIE_PRODUIT)

    assert info.value.translation_key == "echec_favori"


async def test_ajout_bloque_par_datadome(hass: HomeAssistant, auchan):
    entry = await _charge_avec_favoris(hass, auchan)
    auchan.errors["list_add"] = DataDomeChallenge(403, URL_SECRETE)

    with pytest.raises(HomeAssistantError) as info:
        await _ajouter_favori(hass, VITAVIE_PRODUIT)

    assert info.value.translation_key == "bloque"
    assert entry.options["blocked"]


async def test_identifiant_invalide_refuse_sans_requete(hass: HomeAssistant, auchan):
    await _charge_avec_favoris(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(vol.Invalid):
        await _ajouter_favori(hass, "../client/mes-commandes")

    assert auchan.calls == avant


# --- champ `favori` des lignes du panier ------------------------------------------------------------------------------


async def test_lignes_favori_vrai_ou_faux(hass: HomeAssistant, auchan, panier):
    entry = await _charge_avec_favoris(hass, auchan, favoris=_favoris_avec_vitavie())

    lignes = _lignes(hass, entry)

    assert [(ligne["product_id"], ligne["favori"]) for ligne in lignes] == [
        (VITAVIE_PRODUIT, True),
        (LAIT_UHT_PRODUIT, False),
    ]
    # Seul `favori` s'ajoute : les autres champs ne changent pas.
    assert all(set(ligne) == CHAMPS_DES_LIGNES | {"favori"} for ligne in lignes)


async def test_lignes_favori_faux_sans_liste_de_favoris(hass: HomeAssistant, auchan, panier):
    entry = await _charge_ok(hass, auchan)

    assert [ligne["favori"] for ligne in _lignes(hass, entry)] == [False, False]


async def test_lignes_recalculees_quand_les_favoris_changent(hass: HomeAssistant, auchan, panier):
    entry = await _charge_avec_favoris(hass, auchan)
    avant = list(auchan.calls)

    entry.runtime_data.favorites.async_set_updated_data(_favoris_avec_vitavie())
    await hass.async_block_till_done()

    assert [ligne["favori"] for ligne in _lignes(hass, entry)] == [True, False]
    assert auchan.calls == avant  # sans requête

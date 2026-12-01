"""Capteur « Correspondances » : articles de la liste de courses HA → produits favoris Auchan.

La liste de courses est une vraie liste `todo` de Home Assistant (intégration `shopping_list`) ; Auchan est le faux
client des tests des coordinateurs (compteur de requêtes).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.auchan_drive.const import DOMAIN, OPT_FAVORITES_LIST, OPT_SHOPPING_LIST
from custom_components.auchan_drive.core.matching import normalize_label
from custom_components.auchan_drive.core.models import Cart, Money
from custom_components.auchan_drive.core.parsing import parse_cart
from custom_components.auchan_drive.core.parsing.lists import parse_list_products
from custom_components.auchan_drive.correspondances import calculer

from .test_coordinator import _charge, _entree

FIXTURES = Path(__file__).parent.parent / "fixtures"
FAVORIS = "00000000-0000-4000-8000-000000000001"
LISTE = "todo.shopping_list"

BAGUETTE = "1e52de00-1231-4544-833c-d06a5c88f64c"
LAIT = "eaa42e9f-3dd0-43be-89ad-2f0895517f20"
LAIT_ENTIER = "aaaaaaaa-0000-4000-8000-000000000001"
VITAVIE_PRODUIT = "fe940762-4d98-46f6-b193-b7e7dd6ba000"  # au panier (cart.json)
VITAVIE_OFFRE = "03de7d5c-e479-5b05-8e60-2f4035b2636a"


def _favoris() -> list:
    return parse_list_products((FIXTURES / "list_favoris.html").read_text(encoding="utf-8"))


def _deux_laits() -> list:
    favoris = _favoris()
    lait = next(p for p in favoris if p.product_id == LAIT)
    return [*favoris, replace(lait, product_id=LAIT_ENTIER, offer_id="offre-lait-entier", name="Lait entier")]


def _panier() -> Cart:
    return parse_cart(json.loads((FIXTURES / "cart.json").read_text(encoding="utf-8")))


@pytest.fixture
async def liste(hass: HomeAssistant):
    """Liste de courses HA réelle (`todo.shopping_list`), vide, gardée en mémoire seulement (rien sur disque)."""
    with (
        patch("homeassistant.components.shopping_list.common.load_json_array", return_value=[]),
        patch("homeassistant.components.shopping_list.common.save_json"),
    ):
        entree = MockConfigEntry(domain="shopping_list")
        entree.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entree.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert hass.states.get(LISTE) is not None
        yield LISTE


async def _ajouter(hass: HomeAssistant, libelle: str, *, coche: bool = False) -> str:
    """Ajoute un article à la liste de courses ; renvoie son `uid`."""
    await hass.services.async_call("todo", "add_item", {"item": libelle}, target={"entity_id": LISTE}, blocking=True)
    uid = next(i["uid"] for i in await _articles_de_la_liste(hass) if i["summary"] == libelle)
    if coche:
        await hass.services.async_call(
            "todo", "update_item", {"item": uid, "status": "completed"}, target={"entity_id": LISTE}, blocking=True
        )
    await hass.async_block_till_done(wait_background_tasks=True)
    return uid


async def _articles_de_la_liste(hass: HomeAssistant) -> list[dict]:
    reponse = await hass.services.async_call(
        "todo", "get_items", {}, target={"entity_id": LISTE}, blocking=True, return_response=True
    )
    return reponse[LISTE]["items"]


async def _charge_avec_liste(hass: HomeAssistant, auchan, *, favoris=None, options=None, memoire=None, storage=None):
    auchan.results["list_products"] = _favoris() if favoris is None else favoris
    entry = _entree(
        hass, options={OPT_SHOPPING_LIST: LISTE, OPT_FAVORITES_LIST: FAVORIS} if options is None else options
    )
    if memoire is not None:
        storage[f"{DOMAIN}.{entry.entry_id}"] = {"version": 1, "minor_version": 1, "key": "x", "data": memoire}
    await _charge(hass, entry)
    return entry


def _capteur(hass: HomeAssistant, entry):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_correspondances")
    assert entity_id is not None
    return hass.states.get(entity_id)


def _par_libelle(etat) -> dict[str, dict]:
    return {a["libelle"]: a for a in etat.attributes["articles"]}


# --- état du capteur ------------------------------------------------------------------------------------------------


async def test_sans_liste_de_courses(hass: HomeAssistant, auchan):
    entry = await _charge_avec_liste(hass, auchan, options={OPT_FAVORITES_LIST: FAVORIS})

    etat = _capteur(hass, entry)
    assert etat.state == STATE_UNKNOWN
    assert "articles" not in etat.attributes

    # Et `envoyer` est refusé sans aucune requête (ni lecture ni écriture du panier).
    avant = list(auchan.calls)
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "envoyer", {"uid": "u"}, blocking=True)
    assert err.value.translation_key == "liste_indisponible"
    assert auchan.calls == avant


async def test_liste_de_courses_introuvable(hass: HomeAssistant, auchan):
    entry = await _charge_avec_liste(
        hass, auchan, options={OPT_SHOPPING_LIST: "todo.inexistante", OPT_FAVORITES_LIST: FAVORIS}
    )

    assert _capteur(hass, entry).state == STATE_UNKNOWN


async def test_liste_vide(hass: HomeAssistant, auchan, liste):
    entry = await _charge_avec_liste(hass, auchan)

    etat = _capteur(hass, entry)
    assert etat.state == "0"
    assert etat.attributes["articles"] == []


async def test_favori_unique(hass: HomeAssistant, auchan, liste):
    uid = await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan)

    etat = _capteur(hass, entry)
    assert etat.state == "1"
    (article,) = etat.attributes["articles"]
    assert article["uid"] == uid
    assert article["libelle"] == "Du pain"
    assert article["etat"] == "favori"
    (produit,) = article["produits"]
    # Forme d'un produit de `rechercher`, plus `favori`.
    assert produit == {
        "product_id": BAGUETTE,
        "offer_id": "a90bc102-2d5c-518c-97a1-f1f178fc99ad",
        "reference": produit["reference"],
        "nom": "Baguette la mie dinette",
        "marque": "PAIN FRAIS",
        "conditionnement": produit["conditionnement"],
        "prix": 1.1,
        "prix_mesure": produit["prix_mesure"],
        "disponible": True,
        "image": "https://cdn.auchan.fr/media/A0220130614000650792PRIMARY_0x0/B2CD/?width=160&format=jpg",
        "favori": True,
    }


async def test_choix_entre_deux_laits(hass: HomeAssistant, auchan, liste):
    await _ajouter(hass, "2 laits")
    entry = await _charge_avec_liste(hass, auchan, favoris=_deux_laits())

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "choix"
    assert {p["product_id"] for p in article["produits"]} == {LAIT, LAIT_ENTIER}
    assert all(p["favori"] for p in article["produits"])


async def test_aucun_favori(hass: HomeAssistant, auchan, liste):
    await _ajouter(hass, "Papier toilette")
    entry = await _charge_avec_liste(hass, auchan)

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "aucun"
    assert article["produits"] == []


async def test_sans_liste_favoris_tout_est_aucun(hass: HomeAssistant, auchan, liste):
    await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan, options={OPT_SHOPPING_LIST: LISTE})

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "aucun"
    assert "list_products" not in auchan.calls


async def test_favori_indisponible_pas_direct(hass: HomeAssistant, auchan, liste):
    favoris = [replace(p, available=False) if p.product_id == BAGUETTE else p for p in _favoris()]
    await _ajouter(hass, "pain")
    entry = await _charge_avec_liste(hass, auchan, favoris=favoris)

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "aucun"  # pas d'envoi direct d'un produit indisponible
    assert [(p["product_id"], p["disponible"]) for p in article["produits"]] == [(BAGUETTE, False)]


async def test_favori_sans_offre_pas_direct(hass: HomeAssistant, auchan, liste):
    favoris = [replace(p, offer_id=None) if p.product_id == BAGUETTE else p for p in _favoris()]
    await _ajouter(hass, "pain")
    entry = await _charge_avec_liste(hass, auchan, favoris=favoris)

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "aucun"


async def test_un_seul_disponible_parmi_deux(hass: HomeAssistant, auchan, liste):
    favoris = [replace(p, available=False) if p.product_id == LAIT_ENTIER else p for p in _deux_laits()]
    await _ajouter(hass, "lait")
    entry = await _charge_avec_liste(hass, auchan, favoris=favoris)

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "favori"
    assert article["produits"][0]["product_id"] == LAIT  # le disponible d'abord
    assert {p["product_id"] for p in article["produits"]} == {LAIT, LAIT_ENTIER}


async def test_souvenir_en_tete(hass: HomeAssistant, auchan, liste, hass_storage):
    await _ajouter(hass, "Laits")
    souvenir = {"product_id": LAIT_ENTIER, "offer_id": "offre-lait-entier", "nom": "Lait entier", "marque": None}
    entry = await _charge_avec_liste(
        hass,
        auchan,
        favoris=_deux_laits(),
        memoire={"liens": {}, "souvenirs": {normalize_label("2 laits"): {**souvenir, "image": None}}},
        storage=hass_storage,
    )

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "choix"  # deux favoris candidats : jamais d'envoi direct, même avec un souvenir
    assert [p["product_id"] for p in article["produits"]] == [LAIT_ENTIER, LAIT]  # le souvenir en tête


async def test_souvenir_hors_favoris(hass: HomeAssistant, auchan, liste, hass_storage):
    await _ajouter(hass, "Papier toilette")
    souvenir = {"product_id": "p-papier", "offer_id": "o-papier", "nom": "Papier", "marque": "X", "image": None}
    entry = await _charge_avec_liste(
        hass,
        auchan,
        memoire={"liens": {}, "souvenirs": {"papier toilette": souvenir}},
        storage=hass_storage,
    )

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "favori"
    (produit,) = article["produits"]
    assert produit["product_id"] == "p-papier"
    assert produit["favori"] is False


async def test_lien_au_panier(hass: HomeAssistant, auchan, liste, hass_storage):
    uid = await _ajouter(hass, "Lait", coche=True)
    auchan.results["cart"] = _panier()
    lien = {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "libelle": "Lait", "coche_par_nous": True}
    entry = await _charge_avec_liste(
        hass, auchan, memoire={"liens": {uid: lien}, "souvenirs": {}}, storage=hass_storage
    )

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["uid"] == uid
    assert article["etat"] == "panier"


async def test_lien_hors_panier(hass: HomeAssistant, auchan, liste, hass_storage):
    uid = await _ajouter(hass, "Du pain")
    lien = {"product_id": BAGUETTE, "offer_id": "x", "libelle": "Du pain", "coche_par_nous": False}
    entry = await _charge_avec_liste(
        hass, auchan, memoire={"liens": {uid: lien}, "souvenirs": {}}, storage=hass_storage
    )

    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "favori"  # panier vide : la correspondance normale


async def test_coche_a_la_main_absent(hass: HomeAssistant, auchan, liste):
    await _ajouter(hass, "Du pain")
    await _ajouter(hass, "Beurre", coche=True)
    entry = await _charge_avec_liste(hass, auchan)

    etat = _capteur(hass, entry)
    assert etat.state == "1"
    assert set(_par_libelle(etat)) == {"Du pain"}


async def test_articles_non_enregistres(hass: HomeAssistant, auchan, liste):
    entry = await _charge_avec_liste(hass, auchan)

    assert "articles" in _capteur(hass, entry).state_info["unrecorded_attributes"]


# --- recalcul sans requête ------------------------------------------------------------------------------------------


async def test_recalcul_quand_la_liste_change_sans_requete(hass: HomeAssistant, auchan, liste):
    entry = await _charge_avec_liste(hass, auchan)
    avant = list(auchan.calls)

    await _ajouter(hass, "Du pain")
    await _ajouter(hass, "Beurre")
    await hass.async_block_till_done(wait_background_tasks=True)

    etat = _capteur(hass, entry)
    assert etat.state == "2"
    assert _par_libelle(etat)["Beurre"]["etat"] == "favori"
    assert auchan.calls == avant  # aucune requête vers Auchan


async def test_recalcul_quand_le_panier_change(hass: HomeAssistant, auchan, liste, hass_storage):
    uid = await _ajouter(hass, "Lait")
    lien = {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "libelle": "Lait", "coche_par_nous": False}
    entry = await _charge_avec_liste(
        hass, auchan, memoire={"liens": {uid: lien}, "souvenirs": {}}, storage=hass_storage
    )
    assert _capteur(hass, entry).attributes["articles"][0]["etat"] == "favori"
    avant = list(auchan.calls)

    entry.runtime_data.cart.async_set_updated_data(_panier())
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _capteur(hass, entry).attributes["articles"][0]["etat"] == "panier"
    assert auchan.calls == avant


async def test_recalcul_quand_les_favoris_changent(hass: HomeAssistant, auchan, liste):
    await _ajouter(hass, "lait")
    entry = await _charge_avec_liste(hass, auchan)
    assert _capteur(hass, entry).attributes["articles"][0]["etat"] == "favori"
    avant = list(auchan.calls)

    entry.runtime_data.favorites.async_set_updated_data(_deux_laits())
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _capteur(hass, entry).attributes["articles"][0]["etat"] == "choix"
    assert auchan.calls == avant


async def test_recalcul_quand_la_memoire_change(hass: HomeAssistant, auchan, liste):
    await _ajouter(hass, "Papier toilette")
    entry = await _charge_avec_liste(hass, auchan)
    assert _capteur(hass, entry).attributes["articles"][0]["etat"] == "aucun"

    memoire = entry.runtime_data.memoire
    memoire.souvenirs["papier toilette"] = {
        "product_id": "p-papier",
        "offer_id": "o",
        "nom": "Papier",
        "marque": None,
        "image": None,
    }
    memoire.async_notifier()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _capteur(hass, entry).attributes["articles"][0]["etat"] == "favori"


# --- mémoire --------------------------------------------------------------------------------------------------------


async def test_memoire_lue_puis_effacee_avec_l_entree(hass: HomeAssistant, auchan, hass_storage):
    lien = {"product_id": "p", "offer_id": "o", "libelle": "Pain", "coche_par_nous": False}
    memoire = {"liens": {"u1": lien}, "souvenirs": {}, "commandes_vues": ["AROM-1"], "attente_commande": None}
    entry = await _charge_avec_liste(hass, auchan, memoire=memoire, storage=hass_storage)

    assert entry.runtime_data.memoire.liens == {"u1": lien}
    assert entry.runtime_data.memoire.commandes_vues == ["AROM-1"]
    assert entry.runtime_data.memoire.attente_commande is None

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert f"{DOMAIN}.{entry.entry_id}" not in hass_storage


async def test_memoire_absente(hass: HomeAssistant, auchan):
    entry = await _charge_avec_liste(hass, auchan)

    memoire = entry.runtime_data.memoire
    # Base des commandes lue au chargement (liste de courses réglée) : historique vide.
    assert (memoire.liens, memoire.souvenirs, memoire.commandes_vues, memoire.attente_commande) == ({}, {}, [], None)


# --- calcul pur -----------------------------------------------------------------------------------------------------


def _memoire(liens=None, souvenirs=None):
    return SimpleNamespace(liens=liens or {}, souvenirs=souvenirs or {})


def test_calculer_lien_coche_hors_panier_reste_liste():
    items = [{"uid": "a", "summary": "Du pain", "status": "completed"}]
    lien = {"product_id": BAGUETTE, "offer_id": "x", "libelle": "Du pain", "coche_par_nous": True}

    (article,) = calculer(items, Cart("c", 1, [], Money(0)), _favoris(), _memoire(liens={"a": lien}))

    assert article["etat"] == "favori"


def test_calculer_sans_panier():
    items = [{"uid": "a", "summary": "Du pain", "status": "needs_action"}]
    lien = {"product_id": BAGUETTE, "offer_id": "x", "libelle": "Du pain", "coche_par_nous": True}

    (article,) = calculer(items, None, _favoris(), _memoire(liens={"a": lien}))

    assert article["etat"] == "favori"


def test_calculer_souvenir_favori_indisponible_pas_en_tete():
    # Règle : en état `favori`, `produits[0]` est ce qu'`envoyer` envoie. Un souvenir non envoyable n'y est jamais.
    favoris = [replace(p, available=False) if p.product_id == LAIT_ENTIER else p for p in _deux_laits()]
    souvenir = {"product_id": LAIT_ENTIER, "offer_id": "offre-lait-entier", "nom": "Lait entier", "marque": None}
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, favoris, _memoire(souvenirs={"lait": {**souvenir, "image": None}}))

    assert article["etat"] == "favori"
    assert [p["product_id"] for p in article["produits"]] == [LAIT, LAIT_ENTIER]


def test_calculer_souvenir_favori_sans_offre_pas_en_tete():
    favoris = [replace(p, offer_id=None) if p.product_id == LAIT_ENTIER else p for p in _deux_laits()]
    souvenir = {"product_id": LAIT_ENTIER, "offer_id": "offre-lait-entier", "nom": "Lait entier", "marque": None}
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, favoris, _memoire(souvenirs={"lait": {**souvenir, "image": None}}))

    assert article["produits"][0]["product_id"] == LAIT


def test_calculer_souvenir_favori_non_candidat_et_indisponible_en_fin():
    favoris = [replace(p, available=False) if p.product_id == BAGUETTE else p for p in _favoris()]
    souvenir = {"product_id": BAGUETTE, "offer_id": "o", "nom": "Baguette", "marque": None, "image": None}
    items = [{"uid": "a", "summary": "Papier toilette", "status": "needs_action"}]

    (article,) = calculer(items, None, favoris, _memoire(souvenirs={"papier toilette": souvenir}))

    assert article["etat"] == "aucun"
    assert [p["product_id"] for p in article["produits"]] == [BAGUETTE]


def test_calculer_souvenir_hors_favoris_sans_offre_pas_envoyable():
    souvenir = {"product_id": "p-papier", "offer_id": None, "nom": "Papier", "marque": None, "image": None}
    items = [{"uid": "a", "summary": "Papier toilette", "status": "needs_action"}]

    (article,) = calculer(items, None, _favoris(), _memoire(souvenirs={"papier toilette": souvenir}))

    assert article["etat"] == "aucun"
    assert article["produits"][0]["disponible"] is False


def test_calculer_ordre_de_la_liste():
    items = [
        {"uid": "b", "summary": "Beurre", "status": "needs_action"},
        {"uid": "a", "summary": "Du pain", "status": "needs_action"},
    ]

    assert [a["uid"] for a in calculer(items, None, _favoris(), _memoire())] == ["b", "a"]


# --- un seul produit possible : envoi direct ; deux ou plus : choix -------------------------------------------------


def _ids(article: dict) -> list[str]:
    return [p["product_id"] for p in article["produits"]]


def test_deux_favoris_donne_choix():
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, _deux_laits(), _memoire())

    assert article["etat"] == "choix"
    assert set(_ids(article)) == {LAIT, LAIT_ENTIER}


def test_deux_favoris_et_souvenir_donne_choix_souvenir_en_tete():
    souvenir = {"product_id": LAIT_ENTIER, "offer_id": "offre-lait-entier", "nom": "Lait entier", "marque": None}
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, _deux_laits(), _memoire(souvenirs={"lait": {**souvenir, "image": None}}))

    assert article["etat"] == "choix"
    assert _ids(article) == [LAIT_ENTIER, LAIT]  # sans doublon


def test_favori_et_souvenir_differents_donne_choix():
    souvenir = {"product_id": "p-autre", "offer_id": "o-autre", "nom": "Autre lait", "marque": None, "image": None}
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, _favoris(), _memoire(souvenirs={"lait": souvenir}))

    assert article["etat"] == "choix"
    assert _ids(article) == ["p-autre", LAIT]  # le souvenir en tête, puis le favori candidat
    assert [p["favori"] for p in article["produits"]] == [False, True]


def test_favori_et_souvenir_favori_non_candidat_donne_choix():
    # Souvenir : un autre favori, que les mots du libellé ne trouvent pas (choisi à la main).
    souvenir = {"product_id": BAGUETTE, "offer_id": "o", "nom": "Baguette", "marque": None, "image": None}
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, _favoris(), _memoire(souvenirs={"lait": souvenir}))

    assert article["etat"] == "choix"
    assert _ids(article) == [BAGUETTE, LAIT]


def test_un_seul_favori_donne_favori():
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, _favoris(), _memoire())

    assert article["etat"] == "favori"
    assert _ids(article) == [LAIT]


def test_souvenir_identique_au_seul_favori_donne_favori():
    souvenir = {"product_id": LAIT, "offer_id": "o", "nom": "Lait", "marque": None, "image": None}
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, _favoris(), _memoire(souvenirs={"lait": souvenir}))

    assert article["etat"] == "favori"
    assert _ids(article) == [LAIT]  # sans doublon


def test_souvenir_seul_donne_favori():
    souvenir = {"product_id": "p-papier", "offer_id": "o-papier", "nom": "Papier", "marque": None, "image": None}
    items = [{"uid": "a", "summary": "Papier toilette", "status": "needs_action"}]

    (article,) = calculer(items, None, _favoris(), _memoire(souvenirs={"papier toilette": souvenir}))

    assert article["etat"] == "favori"
    assert _ids(article) == ["p-papier"]


def test_souvenir_indisponible_et_un_favori_donne_favori():
    # Un souvenir non envoyable ne compte pas : un seul produit possible, le favori, en tête.
    souvenir = {"product_id": "p-autre", "offer_id": None, "nom": "Autre", "marque": None, "image": None}
    items = [{"uid": "a", "summary": "lait", "status": "needs_action"}]

    (article,) = calculer(items, None, _favoris(), _memoire(souvenirs={"lait": souvenir}))

    assert article["etat"] == "favori"
    assert _ids(article) == [LAIT, "p-autre"]

"""Liste « Panier Auchan » : une ligne du panier = un élément ; supprimer, cocher ou changer « ×N » écrit le panier.

L'écriture (`core.cart_service.set_quantity`) est remplacée par un faux qui passe par le faux client (compteur de
requêtes, erreurs à lever) et note ses arguments.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.components.todo import DATA_COMPONENT
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from custom_components.auchan_drive.const import DOMAIN
from custom_components.auchan_drive.core.errors import (
    ApiError,
    DataDomeChallenge,
    NetworkError,
    NoStoreSelected,
    NotAuthenticated,
)
from custom_components.auchan_drive.core.models import UpdateResult
from custom_components.auchan_drive.core.parsing import parse_cart
from custom_components.auchan_drive.todo import parse_quantity

from .test_coordinator import URL_SECRETE, _charge_ok

FIXTURES = Path(__file__).parent.parent / "fixtures"
TODO = "custom_components.auchan_drive.todo"

VITAVIE = "87290e7e-aa53-4ac8-b7c5-38bfd145c29a"
DEMI_ECREME = "9684ccb4-a557-420b-bb93-2df1a51b9b46"


@pytest.fixture
def ecritures(auchan):
    """Faux `set_quantity` : une « requête » du faux client ; retire ou change la ligne, rend le panier écrit."""
    appels: list[tuple[str, str, int, str | None]] = []

    def faux_set_quantity(client, product_id, offer_id, quantity, *, seller_id=None):
        auchan.call("set_quantity", client.transport)
        appels.append((product_id, offer_id, quantity, seller_id))
        cart = auchan.results["cart"]
        lignes = [
            replace(line, desired=quantity, actual=quantity) if line.product_id == product_id else line
            for line in cart.lines
        ]
        cart.lines = [line for line in lignes if line.desired > 0]
        ecrit = replace(cart, lines=list(cart.lines))
        return UpdateResult(requested=quantity, cart=ecrit, line=ecrit.line_for(product_id))

    with patch(f"{TODO}.set_quantity", side_effect=faux_set_quantity):
        yield appels


@pytest.fixture
def panier(auchan):
    auchan.results["cart"] = parse_cart(json.loads((FIXTURES / "cart.json").read_text(encoding="utf-8")))
    return auchan.results["cart"]


def _todo_id(hass: HomeAssistant, entry) -> str:
    entity_id = er.async_get(hass).async_get_entity_id("todo", DOMAIN, f"{entry.entry_id}_panier")
    assert entity_id is not None
    return entity_id


async def _elements(hass: HomeAssistant, entity_id: str) -> list[dict]:
    reponse = await hass.services.async_call(
        "todo", "get_items", {"entity_id": entity_id}, blocking=True, return_response=True
    )
    return reponse[entity_id]["items"]


async def _renommer(hass: HomeAssistant, entity_id: str, uid: str, resume: str) -> None:
    await hass.services.async_call(
        "todo", "update_item", {"entity_id": entity_id, "item": uid, "rename": resume}, blocking=True
    )


# --- parse_quantity -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("resume", "quantite"),
    [
        ("Lait ×3", 3),
        ("Lait × 4", 4),
        ("Lait × 6 ", 6),
        ("Lait ×0", 0),
        ("Lait 6x1L ×2", 2),  # le nom contient lui-même un « x » : seul le dernier « ×N » final compte
        ("Lait x6 ×10", 10),
        ("×7", 7),
    ],
)
def test_parse_quantity(resume, quantite):
    assert parse_quantity(resume) == quantite


@pytest.mark.parametrize(
    "resume",
    [
        "Lait",
        "Lait ×",
        "Lait ×deux",
        "Lait 6x1L",
        "Lait ×3 bouteilles",
        "Lait ×-2",
        "",
        # Sans nom connu, seul le signe « × » compte : un « x » final peut appartenir au nom (« Pack œufs x12 »).
        "Lait x5",
        "Lait X 6 ",
        "Lait 6x1L x10",
    ],
)
def test_parse_quantity_illisible(resume):
    with pytest.raises(ValueError):
        parse_quantity(resume)


OEUFS = "Œufs frais plein air x12"


@pytest.mark.parametrize(
    ("resume", "nom", "quantite"),
    [
        (f"{OEUFS} ×3", OEUFS, 3),  # seul ce qui suit le nom connu est lu
        (f"{OEUFS} x 3", OEUFS, 3),
        ("Eau minérale x6 ×0", "Eau minérale x6", 0),
        ("Yaourts nature X 4 ×2", "Yaourts nature X 4", 2),
        ("Des œufs ×2", OEUFS, 2),  # nom modifié : « ×N » final
    ],
)
def test_parse_quantity_apres_le_nom(resume, nom, quantite):
    assert parse_quantity(resume, nom) == quantite


@pytest.mark.parametrize(
    ("resume", "nom"),
    [
        (OEUFS, OEUFS),  # suffixe « ×1 » effacé : le « x12 » du nom n'est pas une quantité
        (f"{OEUFS}  ", OEUFS),
        ("Eau minérale x6", "Eau minérale x6"),
        ("Yaourts nature X 4", "Yaourts nature X 4"),
        (f"{OEUFS} ×deux", OEUFS),
        ("Des œufs 6x12", OEUFS),  # nom modifié, « x » collé : pas une quantité
        ("Des œufs x2", OEUFS),  # nom modifié : seul « × » vaut quantité
        ("Pack œufs x12", OEUFS),  # nom modifié ET suffixe effacé : le « x12 » du nom n'est pas une quantité
        ("Des œufs", OEUFS),
    ],
)
def test_parse_quantity_apres_le_nom_illisible(resume, nom):
    with pytest.raises(ValueError):
        parse_quantity(resume, nom)


# --- Entité ---------------------------------------------------------------------------------------------------------


async def test_lignes_du_panier_en_elements(hass: HomeAssistant, auchan, panier):
    entry = await _charge_ok(hass, auchan)
    entity_id = _todo_id(hass, entry)

    etat = hass.states.get(entity_id)
    assert etat.state == "2"  # deux éléments à faire
    assert etat.attributes["supported_features"] == 2 | 4  # DELETE_TODO_ITEM | UPDATE_TODO_ITEM, pas de création
    assert await _elements(hass, entity_id) == [
        {
            "uid": VITAVIE,
            "summary": "Vita'Vie Lait 12 vitamines ×1",
            "status": "needs_action",
            "description": "LACTEL · 6,81 €",
        },
        {
            "uid": DEMI_ECREME,
            "summary": "Lait demi-écrémé UHT ×1",
            "status": "needs_action",
            "description": "LACTEL · 7,59 €",
        },
    ]


async def test_identifiant_et_nom(hass: HomeAssistant, auchan, panier):
    entry = await _charge_ok(hass, auchan)

    registre = er.async_get(hass).async_get(_todo_id(hass, entry))

    assert registre.unique_id == f"{entry.entry_id}_panier"
    assert registre.translation_key == "panier"


async def test_supprimer_retire_la_ligne(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    entity_id = _todo_id(hass, entry)
    ligne = panier.lines[0]

    await hass.services.async_call("todo", "remove_item", {"entity_id": entity_id, "item": VITAVIE}, blocking=True)

    # Quantité 0 ; le vendeur lu au chargement évite une lecture du drive. L'id de ligne, lui, est relu par
    # `set_quantity` dans le panier du site.
    assert ecritures == [(ligne.product_id, ligne.offer_id, 0, "vendeur")]


async def test_supprimer_plusieurs_lignes_une_a_une(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    entity_id = _todo_id(hass, entry)
    a, b = panier.lines

    await hass.services.async_call(
        "todo", "remove_item", {"entity_id": entity_id, "item": [VITAVIE, DEMI_ECREME]}, blocking=True
    )

    assert ecritures == [(a.product_id, a.offer_id, 0, "vendeur"), (b.product_id, b.offer_id, 0, "vendeur")]
    assert auchan.max_in_flight == 1
    assert hass.states.get(entity_id).state == "0"  # panier rendu par la dernière écriture


async def test_supprimer_ignore_un_uid_inconnu(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    entite = hass.data[DATA_COMPONENT].get_entity(_todo_id(hass, entry))
    ligne = panier.lines[1]

    await entite.async_delete_todo_items(["ligne-disparue", DEMI_ECREME])

    assert ecritures == [(ligne.product_id, ligne.offer_id, 0, "vendeur")]


async def test_vendeur_inconnu_si_drive_illisible(hass: HomeAssistant, auchan, panier, ecritures):
    auchan.results["store"] = None
    entry = await _charge_ok(hass, auchan)

    await hass.services.async_call(
        "todo", "remove_item", {"entity_id": _todo_id(hass, entry), "item": VITAVIE}, blocking=True
    )

    assert ecritures[0][3] is None  # `set_quantity` lira le drive lui-même


async def test_cocher_retire_la_ligne(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    entity_id = _todo_id(hass, entry)
    ligne = panier.lines[0]

    await hass.services.async_call(
        "todo", "update_item", {"entity_id": entity_id, "item": VITAVIE, "status": "completed"}, blocking=True
    )

    assert ecritures == [(ligne.product_id, ligne.offer_id, 0, "vendeur")]


async def test_modifier_quantite(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    ligne = panier.lines[1]

    await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, "Lait demi-écrémé UHT ×3")

    assert ecritures == [(ligne.product_id, ligne.offer_id, 3, "vendeur")]


async def test_modifier_quantite_nom_avec_x(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    ligne = panier.lines[1]

    await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, "Lait 6x1L ×2")

    assert ecritures == [(ligne.product_id, ligne.offer_id, 2, "vendeur")]


async def test_modifier_quantite_zero_retire(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    ligne = panier.lines[1]

    await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, "Lait demi-écrémé UHT ×0")

    assert ecritures == [(ligne.product_id, ligne.offer_id, 0, "vendeur")]


async def test_modifier_nom_seul_sans_ecriture(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, "Autre nom ×1")
    await hass.async_block_till_done()

    assert ecritures == []
    # Même quantité : aucune écriture, seulement une relecture (corrige une liste périmée).
    assert auchan.calls == [*avant, "cart"]


def _renomme_ligne(panier, index: int, nom: str) -> None:
    panier.lines[index] = replace(panier.lines[index], name=nom)


async def test_nom_finissant_par_x_suffixe_efface(hass: HomeAssistant, auchan, panier, ecritures):
    _renomme_ligne(panier, 1, OEUFS)
    entry = await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as erreur:
        await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, OEUFS)  # « ×1 » effacé

    assert erreur.value.translation_key == "quantite_invalide"
    assert ecritures == []
    assert auchan.calls == avant


async def test_nom_finissant_par_x_quantite_lue_apres(hass: HomeAssistant, auchan, panier, ecritures):
    _renomme_ligne(panier, 1, OEUFS)
    entry = await _charge_ok(hass, auchan)
    ligne = panier.lines[1]

    await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, f"{OEUFS} ×3")

    assert ecritures == [(ligne.product_id, ligne.offer_id, 3, "vendeur")]


async def test_nom_finissant_par_x_zero_retire(hass: HomeAssistant, auchan, panier, ecritures):
    _renomme_ligne(panier, 1, "Eau minérale x6")
    entry = await _charge_ok(hass, auchan)
    ligne = panier.lines[1]

    await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, "Eau minérale x6 ×0")

    assert ecritures == [(ligne.product_id, ligne.offer_id, 0, "vendeur")]


async def test_nom_modifie_quantite_finale(hass: HomeAssistant, auchan, panier, ecritures):
    _renomme_ligne(panier, 1, OEUFS)
    entry = await _charge_ok(hass, auchan)
    ligne = panier.lines[1]

    await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, "Des œufs ×2")

    assert ecritures == [(ligne.product_id, ligne.offer_id, 2, "vendeur")]


async def test_stock_limite_dans_la_description(hass: HomeAssistant, auchan, panier):
    panier.lines[1] = replace(panier.lines[1], desired=4, actual=2)
    entry = await _charge_ok(hass, auchan)

    elements = await _elements(hass, _todo_id(hass, entry))

    assert elements[1]["summary"] == "Lait demi-écrémé UHT ×4"
    # Forme neutre (aucun texte dans une langue) : 2 servis sur 4 demandés.
    assert elements[1]["description"] == "LACTEL · 7,59 € · ⚠ 2/4"
    assert elements[0]["description"] == "LACTEL · 6,81 €"


async def test_produit_sans_nom(hass: HomeAssistant, auchan, panier, ecritures):
    _renomme_ligne(panier, 1, None)
    entry = await _charge_ok(hass, auchan)
    entity_id = _todo_id(hass, entry)
    ligne = panier.lines[1]

    assert (await _elements(hass, entity_id))[1]["summary"] == "? ×1"
    await _renommer(hass, entity_id, DEMI_ECREME, "? ×2")

    assert ecritures == [(ligne.product_id, ligne.offer_id, 2, "vendeur")]


@pytest.mark.parametrize(
    ("resume", "cle"),
    [
        ("Lait demi-écrémé UHT", "quantite_invalide"),  # sans quantité
        ("Lait demi-écrémé UHT ×deux", "quantite_invalide"),  # lettres
        ("Lait demi-écrémé UHT ×-2", "quantite_invalide"),  # négatif
        ("Lait demi-écrémé UHT ×13", "quantite_trop_grande"),  # au-delà de 12
    ],
    ids=["sans_quantite", "lettres", "negatif", "au_dela_de_12"],
)
async def test_modifier_resume_invalide(hass: HomeAssistant, auchan, panier, ecritures, resume, cle):
    entry = await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as erreur:
        await _renommer(hass, _todo_id(hass, entry), DEMI_ECREME, resume)

    assert erreur.value.translation_domain == DOMAIN
    assert erreur.value.translation_key == cle
    assert ecritures == []
    assert auchan.calls == avant  # aucune requête


async def test_a_jour_apres_modification_sans_relecture(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    entity_id = _todo_id(hass, entry)
    lectures = auchan.calls.count("cart")

    await _renommer(hass, entity_id, DEMI_ECREME, "Lait demi-écrémé UHT ×3")
    await hass.async_block_till_done()

    # Le panier rendu par l'écriture met la liste à jour : aucune lecture de plus.
    assert auchan.calls.count("cart") == lectures
    elements = await _elements(hass, entity_id)
    assert elements[1]["summary"] == "Lait demi-écrémé UHT ×3"


async def test_a_jour_immediatement_meme_apres_un_rafraichissement_recent(
    hass: HomeAssistant, auchan, panier, ecritures
):
    """Une relecture toute récente (anti-rebond de 10 s en cours) ne doit pas différer la mise à jour de la liste."""
    entry = await _charge_ok(hass, auchan)
    entity_id = _todo_id(hass, entry)
    await entry.runtime_data.cart.async_request_refresh()  # ouvre la fenêtre d'anti-rebond
    lectures = auchan.calls.count("cart")
    avant = int(hass.states.get(entity_id).state)

    # Sans avancer le temps ni attendre : à la fin du service, la liste est déjà à jour.
    await hass.services.async_call(
        "todo", "update_item", {"entity_id": entity_id, "item": DEMI_ECREME, "status": "completed"}, blocking=True
    )

    assert auchan.calls.count("cart") == lectures  # panier rendu par l'écriture, pas relu
    assert int(hass.states.get(entity_id).state) == avant - 1


@pytest.mark.parametrize(
    ("erreur", "cle"),
    [
        (NetworkError("réseau"), "echec_panier"),
        (DataDomeChallenge(403, URL_SECRETE), "bloque"),
        (NotAuthenticated("session"), "session_expiree"),
        (ApiError(400, "/cart/update", '{"code":"99001"}'), "article_indisponible"),
        (ApiError(400, "/cart/update", '{"code":"99005"}'), "article_indisponible"),
        (ApiError(400, "/cart/update", '{"code":"99007"}'), "article_indisponible"),
        (ApiError(400, "/cart/update", '{"code":"99006"}'), "quantite_max_auchan"),
        (NoStoreSelected(), "aucun_drive"),
    ],
)
async def test_erreur_d_ecriture_traduite(hass: HomeAssistant, auchan, panier, ecritures, erreur, cle):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["set_quantity"] = erreur

    with pytest.raises(HomeAssistantError) as info:
        await hass.services.async_call(
            "todo", "remove_item", {"entity_id": _todo_id(hass, entry), "item": VITAVIE}, blocking=True
        )
    await hass.async_block_till_done()

    assert info.value.translation_domain == DOMAIN
    assert info.value.translation_key == cle
    assert URL_SECRETE not in str(info.value)
    reauth = entry.async_get_active_flows(hass, {config_entries.SOURCE_REAUTH})
    assert bool(list(reauth)) is (cle == "session_expiree")


async def test_ecriture_refusee_si_bloque(hass: HomeAssistant, auchan, panier, ecritures):
    entry = await _charge_ok(hass, auchan)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "blocked": "2026-11-30T00:00:00+00:00"})
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await hass.services.async_call(
            "todo", "remove_item", {"entity_id": _todo_id(hass, entry), "item": VITAVIE}, blocking=True
        )

    assert info.value.translation_key == "bloque"
    assert auchan.calls == avant


async def test_aucun_drive_sans_journal_d_erreur(hass: HomeAssistant, auchan, panier, ecritures, caplog):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["set_quantity"] = NoStoreSelected()

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "todo", "remove_item", {"entity_id": _todo_id(hass, entry), "item": VITAVIE}, blocking=True
        )

    assert not [r for r in caplog.records if r.levelname == "ERROR"]

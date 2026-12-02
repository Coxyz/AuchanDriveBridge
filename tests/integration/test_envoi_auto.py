"""Envoi automatique (option `envoi_auto`) : un nouvel article de la liste de courses qui n'a qu'un produit possible
(état `favori` des correspondances) part seul au panier, comme un appui sur ★ (action `envoyer` sans produit).

La liste de courses est une vraie liste `todo` (`shopping_list`, en mémoire) ; Auchan est le faux client des tests des
coordinateurs, et l'écriture (`set_quantity`) le faux de `test_envoyer` (compteur de requêtes).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.auchan_drive.const import (
    DOMAIN,
    OPT_BLOCKED,
    OPT_ENVOI_AUTO,
    OPT_FAVORITES_LIST,
    OPT_SHOPPING_LIST,
)
from custom_components.auchan_drive.core.errors import NetworkError
from custom_components.auchan_drive.core.matching import normalize_label
from custom_components.auchan_drive.core.models import ShoppingList

from .test_correspondances import (
    BAGUETTE,
    FAVORIS,
    LISTE,
    _ajouter,
    _articles_de_la_liste,
    _charge_avec_liste,
    _deux_laits,
    _favoris,
)
from .test_envoyer import BAGUETTE_OFFRE, panier_du_site, panier_vide, statut

EVENEMENT = "auchan_drive_envoi_auto"
OPTIONS = {OPT_SHOPPING_LIST: LISTE, OPT_FAVORITES_LIST: FAVORIS, OPT_ENVOI_AUTO: True}
FRUITS = [
    "pomme",
    "poire",
    "banane",
    "orange",
    "citron",
    "kiwi",
    "mangue",
    "ananas",
    "cerise",
    "abricot",
    "prune",
    "melon",
]


async def _charge_auto(hass: HomeAssistant, auchan, **kwargs):
    return await _charge_avec_liste(hass, auchan, options=dict(OPTIONS), **kwargs)


async def _attendre(hass: HomeAssistant) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


def _resultats(evenements) -> list[tuple[str, str]]:
    return [(e.data["libelle"], e.data["resultat"]) for e in evenements]


# --- réglage ----------------------------------------------------------------------------------------------------------


def test_traductions_de_l_option():
    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    for fichier in ("strings.json", "translations/fr.json", "translations/en.json"):
        etape = json.loads((racine / fichier).read_text(encoding="utf-8"))["options"]["step"]["init"]
        assert OPT_ENVOI_AUTO in etape["data"]
        assert OPT_ENVOI_AUTO in etape["data_description"]


async def test_option_reglee_par_le_formulaire(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    auchan.results["lists"] = [ShoppingList(FAVORIS, "Favoris")]
    await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {OPT_SHOPPING_LIST: LISTE, OPT_FAVORITES_LIST: FAVORIS, OPT_ENVOI_AUTO: True}
    )
    await _attendre(hass)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[OPT_ENVOI_AUTO] is True
    # Activation : les articles déjà présents forment la base, rien n'est envoyé.
    assert ecritures == []
    assert evenements == []

    # Option retirée : la clé disparaît, la base est oubliée.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {OPT_SHOPPING_LIST: LISTE, OPT_FAVORITES_LIST: FAVORIS, OPT_ENVOI_AUTO: False}
    )
    await _attendre(hass)
    assert OPT_ENVOI_AUTO not in entry.options
    assert entry.runtime_data.memoire.articles_vus is None


# --- comportement -----------------------------------------------------------------------------------------------------


async def test_option_desactivee_rien(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_avec_liste(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)

    await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == []
    assert evenements == []
    assert entry.runtime_data.memoire.articles_vus is None


async def test_activation_articles_existants_non_envoyes(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    pain = await _ajouter(hass, "Du pain")
    evenements = async_capture_events(hass, EVENEMENT)

    entry = await _charge_auto(hass, auchan)

    assert ecritures == []
    assert evenements == []
    memoire = entry.runtime_data.memoire
    assert memoire.articles_vus == {pain: normalize_label("Du pain")}
    assert memoire.liste_articles_vus == LISTE


async def test_nouvel_article_favori_envoye(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)

    uid = await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]
    runtime = entry.runtime_data
    assert runtime.cart.data.line_for(BAGUETTE).desired == 1
    assert runtime.memoire.liens[uid]["product_id"] == BAGUETTE
    assert runtime.memoire.liens[uid]["coche_par_nous"] is True
    assert await statut(hass, uid) == "completed"
    assert uid in runtime.memoire.articles_vus
    assert [e.data for e in evenements] == [{"uid": uid, "libelle": "Du pain", "resultat": "envoye"}]


async def test_nouveaux_articles_choix_et_aucun(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_auto(hass, auchan, favoris=_deux_laits())
    evenements = async_capture_events(hass, EVENEMENT)

    laits = await _ajouter(hass, "2 laits")
    papier = await _ajouter(hass, "Papier toilette")
    await _attendre(hass)

    assert ecritures == []
    assert _resultats(evenements) == [("2 laits", "choix"), ("Papier toilette", "aucun")]
    vus = entry.runtime_data.memoire.articles_vus
    assert laits in vus
    assert papier in vus
    assert await statut(hass, laits) == "needs_action"

    # Plus tard, « 2 laits » n'a plus qu'un produit possible : il n'est jamais renvoyé (pas de surprise).
    favorites = entry.runtime_data.favorites
    favorites.async_set_updated_data(_favoris())
    await _ajouter(hass, "Autre chose")
    await _attendre(hass)

    assert ecritures == []
    assert _resultats(evenements)[2:] == [("Autre chose", "aucun")]


async def test_article_deja_au_panier_lie_sans_hausse(hass: HomeAssistant, auchan, liste, ecritures):
    modele = panier_du_site().lines[0]
    baguette = replace(modele, line_id="l-baguette", product_id=BAGUETTE, offer_id=BAGUETTE_OFFRE, desired=1, actual=1)
    auchan.results["cart"] = replace(panier_vide(), lines=[baguette])
    entry = await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)

    uid = await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == []  # rien d'écrit : `max(actuelle, 1)`
    runtime = entry.runtime_data
    assert runtime.cart.data.line_for(BAGUETTE).desired == 1
    assert runtime.memoire.liens[uid]["product_id"] == BAGUETTE
    assert await statut(hass, uid) == "completed"
    assert _resultats(evenements) == [("Du pain", "envoye")]


async def test_favoris_inconnus_rien_et_pas_marque_vu(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    auchan.errors["list_products"] = NetworkError("x")
    entry = await _charge_auto(hass, auchan)
    runtime = entry.runtime_data
    assert runtime.favorites.data is None
    evenements = async_capture_events(hass, EVENEMENT)

    uid = await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == []
    assert evenements == []
    assert uid not in runtime.memoire.articles_vus

    # Favoris enfin lus : l'article est traité.
    del auchan.errors["list_products"]
    await runtime.favorites.async_refresh()
    await _attendre(hass)

    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]
    assert _resultats(evenements) == [("Du pain", "envoye")]


async def test_bloque_rien(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)
    # Blocage posé sans rechargement (comme `_async_block`) : options changées sur place.
    hass.config_entries.async_update_entry(entry, options={**entry.options, OPT_BLOCKED: "2026-12-01T00:00:00"})
    avant = list(auchan.calls)

    uid = await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == []
    assert evenements == []
    assert auchan.calls == avant
    assert uid not in entry.runtime_data.memoire.articles_vus


async def test_session_perdue_rien(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)
    entry.runtime_data.auth_failed = True
    avant = list(auchan.calls)

    uid = await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == []
    assert evenements == []
    assert auchan.calls == avant
    assert uid not in entry.runtime_data.memoire.articles_vus


async def test_echec_d_envoi_journalise_article_vu(hass: HomeAssistant, auchan, liste, ecritures, caplog):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)
    auchan.errors["set_quantity"] = NetworkError("secret-reponse")

    uid = await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert _resultats(evenements) == [("Du pain", "echec")]
    assert uid in entry.runtime_data.memoire.articles_vus
    assert await statut(hass, uid) == "needs_action"
    assert "secret-reponse" not in caplog.text
    assert "HomeAssistantError" in caplog.text

    # Jamais renvoyé ensuite.
    del auchan.errors["set_quantity"]
    await _ajouter(hass, "Papier toilette")
    await _attendre(hass)
    assert ecritures == []


def _favoris_fruits() -> list:
    modele = next(p for p in _favoris() if p.product_id == BAGUETTE)
    return [
        replace(
            modele,
            product_id=f"00000000-0000-4000-8000-{i:012d}",
            offer_id=f"00000000-0000-4000-9000-{i:012d}",
            name=f"{fruit.capitalize()} bio",
        )
        for i, fruit in enumerate(FRUITS)
    ]


async def _ajouter_d_un_coup(hass: HomeAssistant, entry, libelles: list[str]) -> None:
    """Articles ajoutés pendant un passage en cours : vus ensemble au passage suivant."""
    async with entry.runtime_data.envoi_auto_verrou:
        for libelle in libelles:
            await hass.services.async_call(
                "todo", "add_item", {"item": libelle}, target={"entity_id": LISTE}, blocking=True
            )
    await _attendre(hass)


async def test_six_nouveaux_d_un_coup_aucun_envoi(hass: HomeAssistant, auchan, liste, ecritures, caplog):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_auto(hass, auchan, favoris=_favoris_fruits())
    evenements = async_capture_events(hass, EVENEMENT)

    await _ajouter_d_un_coup(hass, entry, FRUITS[:6])

    assert ecritures == []
    assert _resultats(evenements) == [(fruit, "ignore") for fruit in FRUITS[:6]]
    assert len(entry.runtime_data.memoire.articles_vus) == 6  # tous vus : ils ne partiront jamais
    assert "6" in caplog.text
    assert "pomme" not in caplog.text  # ni libellé ni uid dans le journal


async def test_deux_nouveaux_d_un_coup_envoyes(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    entry = await _charge_auto(hass, auchan, favoris=_favoris_fruits())
    evenements = async_capture_events(hass, EVENEMENT)

    await _ajouter_d_un_coup(hass, entry, FRUITS[:2])

    assert len(ecritures) == 2
    assert _resultats(evenements) == [(FRUITS[0], "envoye"), (FRUITS[1], "envoye")]


async def test_uid_changes_memes_libelles_rien_envoye(hass: HomeAssistant, auchan, liste, ecritures):
    """Resynchronisation de la liste : mêmes articles, nouveaux uid → même article ré-identifié, rien d'envoyé."""
    auchan.results["cart"] = panier_vide()
    pain = await _ajouter(hass, "Du pain")
    papier = await _ajouter(hass, "Papier toilette")
    entry = await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)

    async with entry.runtime_data.envoi_auto_verrou:
        await hass.services.async_call(
            "todo", "remove_item", {"item": [pain, papier]}, target={"entity_id": LISTE}, blocking=True
        )
        for libelle in ("Du pain", "Papier toilette"):
            await hass.services.async_call(
                "todo", "add_item", {"item": libelle}, target={"entity_id": LISTE}, blocking=True
            )
    await _attendre(hass)

    assert ecritures == []
    assert evenements == []
    nouveaux = {i["uid"] for i in await _articles_de_la_liste(hass)}
    assert nouveaux.isdisjoint({pain, papier})
    assert nouveaux <= set(entry.runtime_data.memoire.articles_vus)


async def test_meme_libelle_qu_un_article_coche_traite(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    await _ajouter(hass, "Du pain", coche=True)
    await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)

    await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]
    assert _resultats(evenements) == [("Du pain", "envoye")]


async def test_meme_libelle_qu_un_article_retire_traite(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    ancien = await _ajouter(hass, "Du pain")
    await _charge_auto(hass, auchan)
    evenements = async_capture_events(hass, EVENEMENT)
    await hass.services.async_call(
        "todo", "remove_item", {"item": [ancien]}, target={"entity_id": LISTE}, blocking=True
    )
    await _attendre(hass)

    await _ajouter(hass, "Du pain")
    await _attendre(hass)

    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]
    assert _resultats(evenements) == [("Du pain", "envoye")]


def test_ancienne_forme_de_la_base_migree():
    from custom_components.auchan_drive.memoire import table_des_vus

    assert table_des_vus(["a", "b"]) == {"a": "", "b": ""}
    assert table_des_vus({"a": "pain", "b": None}) == {"a": "pain", "b": ""}
    assert table_des_vus("x") is None


async def test_redemarrage_base_persistee(hass: HomeAssistant, auchan, liste, ecritures, hass_storage):
    auchan.results["cart"] = panier_vide()
    papier = await _ajouter(hass, "Papier toilette")
    entry = await _charge_auto(hass, auchan)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _attendre(hass)
    assert hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]["articles_vus"] == {
        papier: normalize_label("Papier toilette")
    }

    # Article ajouté pendant l'arrêt : traité au chargement.
    evenements = async_capture_events(hass, EVENEMENT)
    pain = await _ajouter(hass, "Du pain")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _attendre(hass)

    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]
    assert [e.data["uid"] for e in evenements] == [pain]
    assert set(entry.runtime_data.memoire.articles_vus) == {papier, pain}


async def test_liste_changee_nouvelle_base_sans_envoi(hass: HomeAssistant, auchan, liste, ecritures, hass_storage):
    auchan.results["cart"] = panier_vide()
    pain = await _ajouter(hass, "Du pain")
    evenements = async_capture_events(hass, EVENEMENT)

    entry = await _charge_auto(
        hass,
        auchan,
        memoire={"articles_vus": ["ancien"], "liste_articles_vus": "todo.autre_liste"},
        storage=hass_storage,
    )

    assert ecritures == []
    assert evenements == []
    memoire = entry.runtime_data.memoire
    assert memoire.articles_vus == {pain: normalize_label("Du pain")}
    assert memoire.liste_articles_vus == LISTE

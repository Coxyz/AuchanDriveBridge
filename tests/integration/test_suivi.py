"""Suivi liste de courses ↔ panier, et détection d'une commande passée sur le site (`suivi.py`).

Le « site » est simulé : le faux client rend un nouveau panier (`auchan.results["cart"]`) et un historique des
commandes (`auchan.results["orders"]`, fixture `orders_liste.html` : AROM-000000001 et 3 « Retirée », 2 « Annulée »).
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.auchan_drive.const import DOMAIN
from custom_components.auchan_drive.core.errors import NetworkError, NotAuthenticated
from custom_components.auchan_drive.core.models import OrderHistory, OrderSummary
from custom_components.auchan_drive.core.parsing.orders import parse_orders

from .test_correspondances import (
    LISTE,
    VITAVIE_OFFRE,
    VITAVIE_PRODUIT,
    _ajouter,
    _articles_de_la_liste,
    _charge_avec_liste,
)
from .test_envoyer import envoyer, panier_du_site, panier_vide

FIXTURES = Path(__file__).parent.parent / "fixtures"
DEMI_ECREME = "2195be55-0125-4266-9da4-360388afa760"
DEMI_ECREME_OFFRE = "b132c8db-1f19-56d3-95ef-a9fb559cc7b8"
SUPPRESSION = "homeassistant.components.shopping_list.todo.ShoppingTodoListEntity.async_delete_todo_items"


def historique_du_site() -> OrderHistory:
    return parse_orders((FIXTURES / "orders_liste.html").read_text(encoding="utf-8"))


async def _statuts(hass: HomeAssistant) -> dict[str, str]:
    return {i["summary"]: i["status"] for i in await _articles_de_la_liste(hass)}


async def _site(hass: HomeAssistant, auchan, entry, cart, historique: OrderHistory | None = None) -> None:
    auchan.results["cart"] = cart
    if historique is not None:
        auchan.results["orders"] = historique
    await entry.runtime_data.cart.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def _avec_un_envoi(hass: HomeAssistant, auchan, *, memoire=None, storage=None):
    """Panier du site (deux laits) ; « Lait » envoyé (Vita'Vie, déjà au panier : coché par nous), « Beurre » coché à
    la main, « Farine » à faire."""
    auchan.results["cart"] = panier_du_site()
    lait = await _ajouter(hass, "Lait")
    await _ajouter(hass, "Beurre", coche=True)
    await _ajouter(hass, "Farine")
    entry = await _charge_avec_liste(hass, auchan, memoire=memoire, storage=storage)
    await envoyer(hass, lait, product_id=VITAVIE_PRODUIT, offer_id=VITAVIE_OFFRE)
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}
    return entry, lait


# --- suivi ------------------------------------------------------------------------------------------------------------


async def test_produit_retire_decoche(hass: HomeAssistant, auchan, liste, ecritures):
    entry, lait = await _avec_un_envoi(hass, auchan)
    lectures = auchan.calls.count("orders")

    # Retiré sur le site (le panier garde une ligne) : une lecture de l'historique, aucune commande nouvelle.
    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id != VITAVIE_PRODUIT]
    await _site(hass, auchan, entry, cart, OrderHistory([commande("AROM-1", jour=date(2026, 1, 1))]))

    assert await _statuts(hass) == {"Lait": "needs_action", "Beurre": "completed", "Farine": "needs_action"}
    memoire = entry.runtime_data.memoire
    assert memoire.liens[lait]["coche_par_nous"] is False
    assert auchan.calls.count("orders") == lectures + 1
    assert memoire.commandes_vues == ["AROM-1"]  # fusionnée
    assert memoire.attente_commande is None  # pas d'attente


async def test_produit_revenu_coche(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id != VITAVIE_PRODUIT]
    await _site(hass, auchan, entry, cart)

    await _site(hass, auchan, entry, panier_du_site())

    assert (await _statuts(hass))["Lait"] == "completed"


async def test_coche_a_la_main_jamais_decoche(hass: HomeAssistant, auchan, liste, hass_storage):
    auchan.results["cart"] = panier_du_site()
    uid = await _ajouter(hass, "Lait", coche=True)
    lien = {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "libelle": "Lait", "coche_par_nous": False}
    entry = await _charge_avec_liste(
        hass, auchan, memoire={"liens": {uid: lien}, "souvenirs": {}, "commandes_vues": []}, storage=hass_storage
    )

    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id != VITAVIE_PRODUIT]
    await _site(hass, auchan, entry, cart)

    assert (await _statuts(hass))["Lait"] == "completed"
    assert auchan.calls.count("orders") == 1  # la base ; un article coché à la main ne fait rien lire


async def test_pas_d_ecriture_si_deja_dans_le_bon_etat(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    ecrits: list = []
    hass.bus.async_listen("call_service", lambda e: ecrits.append(e.data["service"]))

    await _site(hass, auchan, entry, panier_du_site())

    assert "get_items" in ecrits  # le suivi a bien lu la liste
    assert "update_item" not in ecrits
    assert "remove_item" not in ecrits


async def test_article_supprime_lien_oublie(hass: HomeAssistant, auchan, liste, ecritures):
    entry, lait = await _avec_un_envoi(hass, auchan)
    await hass.services.async_call("todo", "remove_item", {"item": lait}, target={"entity_id": "todo.shopping_list"})
    await hass.async_block_till_done(wait_background_tasks=True)

    await _site(hass, auchan, entry, panier_du_site())

    assert lait not in entry.runtime_data.memoire.liens


async def test_retrait_hors_commande_oublie_le_souvenir(hass: HomeAssistant, auchan, liste, ecritures):
    entry, lait = await _avec_un_envoi(hass, auchan)
    memoire = entry.runtime_data.memoire
    assert memoire.souvenirs["lait"]["product_id"] == VITAVIE_PRODUIT
    autre = {"product_id": "p-farine", "offer_id": "o", "nom": "Farine", "marque": None, "image": None}
    memoire.souvenirs["farine"] = autre

    # Retiré sur le site, aucune commande : l'article redevient à faire et le libellé n'est plus associé au produit.
    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id != VITAVIE_PRODUIT]
    await _site(hass, auchan, entry, cart, OrderHistory([commande("AROM-1", jour=date(2026, 1, 1))]))

    assert (await _statuts(hass))["Lait"] == "needs_action"
    assert "lait" not in memoire.souvenirs
    assert memoire.souvenirs["farine"] == autre  # les autres souvenirs sont gardés
    assert lait in memoire.liens


async def test_retrait_garde_un_souvenir_d_un_autre_produit(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    memoire = entry.runtime_data.memoire
    memoire.souvenirs["lait"] = {**memoire.souvenirs["lait"], "product_id": DEMI_ECREME}

    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id != VITAVIE_PRODUIT]
    await _site(hass, auchan, entry, cart)

    assert (await _statuts(hass))["Lait"] == "needs_action"
    assert memoire.souvenirs["lait"]["product_id"] == DEMI_ECREME  # le souvenir ne désigne pas le produit sorti


# --- détection de commande ------------------------------------------------------------------------------------------


def aujourd_hui() -> date:
    return dt_util.now().date()


def commande(order_id: str, etat: str = "Retirée", jour: date | None = None) -> OrderSummary:
    return OrderSummary(order_id, etat, jour)


def _vieillir(entry, minutes: int) -> None:
    """Le panier a été vidé il y a `minutes` minutes (même jour : la fenêtre de date ne change pas)."""
    memoire = entry.runtime_data.memoire
    assert memoire.attente_commande is not None
    memoire.attente_commande -= minutes * 60


async def test_commande_detectee_vide_les_coches(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)  # base des commandes : historique vide
    assert entry.runtime_data.memoire.commandes_vues == []

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10", jour=aujourd_hui())]))

    # Tous les cochés retirés (« Beurre » coché à la main compris : la liste sert aux courses) ; le reste gardé.
    assert await _statuts(hass) == {"Farine": "needs_action"}
    memoire = entry.runtime_data.memoire
    assert memoire.liens == {}
    assert memoire.commandes_vues == ["AROM-10"]
    assert memoire.attente_commande is None


async def test_souvenir_garde_apres_commande(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10", jour=aujourd_hui())]))

    memoire = entry.runtime_data.memoire
    assert memoire.liens == {}
    assert memoire.souvenirs["lait"]["product_id"] == VITAVIE_PRODUIT  # produit commandé : souvenir gardé


async def test_commande_de_la_veille_detectee(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    veille = aujourd_hui() - timedelta(days=1)

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10", jour=veille)]))

    assert await _statuts(hass) == {"Farine": "needs_action"}


async def test_ancienne_commande_non_vue_rien_supprime(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)  # base vide ; la fixture est datée du 1er janvier 2026
    memoire = entry.runtime_data.memoire

    await _site(hass, auchan, entry, panier_vide(), historique_du_site())

    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}
    assert memoire.attente_commande is not None  # moins d'une heure : on attend encore
    assert set(memoire.commandes_vues) == {"AROM-000000001", "AROM-000000002", "AROM-000000003"}  # fusionnées

    _vieillir(entry, 61)
    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == {"Lait": "needs_action", "Beurre": "completed", "Farine": "needs_action"}
    assert memoire.attente_commande is None


@pytest.mark.parametrize("etat", ["Annulée", "Annulee", "Commande annulée", "ANNULÉE"])
async def test_commande_annulee_ignoree(hass: HomeAssistant, auchan, liste, ecritures, etat):
    entry, lait = await _avec_un_envoi(hass, auchan)

    annulee = OrderHistory([commande("AROM-10", etat, aujourd_hui())])
    await _site(hass, auchan, entry, panier_vide(), annulee)

    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}
    memoire = entry.runtime_data.memoire
    assert "AROM-10" in memoire.commandes_vues  # ne déclenchera jamais : fusionnée
    assert lait in memoire.liens

    _vieillir(entry, 61)
    await _site(hass, auchan, entry, panier_vide())
    assert await _statuts(hass) == {"Lait": "needs_action", "Beurre": "completed", "Farine": "needs_action"}


async def test_commande_sans_date_ne_declenche_pas(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10")]))

    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}
    assert entry.runtime_data.memoire.attente_commande is not None


async def test_commande_apparue_en_retard(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([]))
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10", jour=aujourd_hui())]))

    assert await _statuts(hass) == {"Farine": "needs_action"}


async def test_vidage_manuel_decoche_apres_1_h(hass: HomeAssistant, auchan, liste, ecritures):
    ancienne = OrderHistory([commande("AROM-1", jour=aujourd_hui())])
    auchan.results["orders"] = ancienne  # base : une commande déjà passée aujourd'hui
    entry, _ = await _avec_un_envoi(hass, auchan)
    assert entry.runtime_data.memoire.commandes_vues == ["AROM-1"]

    await _site(hass, auchan, entry, panier_vide(), ancienne)
    _vieillir(entry, 59)
    await _site(hass, auchan, entry, panier_vide())
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}

    _vieillir(entry, 2)
    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == {"Lait": "needs_action", "Beurre": "completed", "Farine": "needs_action"}
    assert entry.runtime_data.memoire.attente_commande is None


async def test_commande_pendant_l_arret_puis_vidage_manuel(hass: HomeAssistant, auchan, liste, ecritures, hass_storage):
    # Base ancienne en mémoire ; pendant l'arrêt de HA, une commande a été passée (aujourd'hui).
    auchan.results["orders"] = OrderHistory([commande("AROM-1"), commande("AROM-20", jour=aujourd_hui())])
    memoire = {"liens": {}, "souvenirs": {}, "commandes_vues": ["AROM-1"]}
    entry, _ = await _avec_un_envoi(hass, auchan, memoire=memoire, storage=hass_storage)
    assert entry.runtime_data.memoire.commandes_vues == ["AROM-1", "AROM-20"]  # fusionnée au chargement

    # Puis le panier est vidé à la main sur le site : rien n'est supprimé de la liste.
    await _site(hass, auchan, entry, panier_vide())
    _vieillir(entry, 61)
    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == {"Lait": "needs_action", "Beurre": "completed", "Farine": "needs_action"}


async def test_suppression_epargne_les_articles_au_panier(hass: HomeAssistant, auchan, liste, ecritures):
    entry, lait = await _avec_un_envoi(hass, auchan)
    await _site(hass, auchan, entry, panier_vide(), OrderHistory([]))  # vidé ; commande pas encore visible

    # Nouveau panier commencé (le lait y est) ; la commande apparaît.
    await _site(hass, auchan, entry, panier_du_site(), OrderHistory([commande("AROM-10", jour=aujourd_hui())]))

    assert await _statuts(hass) == {"Lait": "completed", "Farine": "needs_action"}
    memoire = entry.runtime_data.memoire
    assert lait in memoire.liens  # lien gardé : le produit est au panier
    assert memoire.attente_commande is None


async def test_pas_de_fusion_au_chargement_pendant_l_attente(
    hass: HomeAssistant, auchan, liste, ecritures, hass_storage
):
    lait = await _ajouter(hass, "Lait", coche=True)
    lien = {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "libelle": "Lait", "coche_par_nous": True}
    memoire = {
        "liens": {lait: lien},
        "souvenirs": {},
        "commandes_vues": ["AROM-1"],
        "attente_commande": dt_util.utcnow().timestamp(),
        "liste_suivie": LISTE,
    }
    auchan.results["cart"] = panier_vide()
    auchan.results["orders"] = OrderHistory([commande("AROM-20", jour=aujourd_hui())])
    entry = await _charge_avec_liste(hass, auchan, memoire=memoire, storage=hass_storage)

    assert "orders" not in auchan.calls  # attente en cours : la règle de la détection s'applique
    assert entry.runtime_data.memoire.commandes_vues == ["AROM-1"]

    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == {}
    assert entry.runtime_data.memoire.commandes_vues == ["AROM-1", "AROM-20"]


async def test_historique_inconnu_rien_pendant_24_h(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    memoire = entry.runtime_data.memoire

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([], unknown=True))
    assert memoire.attente_commande is not None
    await _site(hass, auchan, entry, panier_vide())  # relu à chaque lecture du panier : toujours rien
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}
    assert auchan.calls.count("orders") == 3  # base + une lecture par mise à jour du panier

    # Au-delà de 24 h : fin de l'attente, rien supprimé, rien décoché, et plus tard non plus.
    memoire.attente_commande = (dt_util.utcnow() - timedelta(hours=25)).timestamp()
    await _site(hass, auchan, entry, panier_vide())
    assert memoire.attente_commande is None
    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}
    assert auchan.calls.count("orders") == 4


async def test_ecriture_ha_qui_vide_le_panier_pas_de_detection(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    lectures = auchan.calls.count("orders")

    for product_id, offer_id in (
        (VITAVIE_PRODUIT, VITAVIE_OFFRE),
        (DEMI_ECREME, "b132c8db-1f19-56d3-95ef-a9fb559cc7b8"),
    ):
        await hass.services.async_call(
            DOMAIN, "regler_quantite", {"product_id": product_id, "offer_id": offer_id, "quantite": 0}, blocking=True
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.runtime_data.cart.data.lines == []
    assert entry.runtime_data.memoire.attente_commande is None
    assert auchan.calls.count("orders") == lectures
    assert (await _statuts(hass))["Lait"] == "needs_action"  # simple suivi


async def test_ecriture_de_la_liste_panier_pas_de_detection(hass: HomeAssistant, auchan, liste, ecritures):
    from homeassistant.helpers import entity_registry as er

    entry, _ = await _avec_un_envoi(hass, auchan)
    panier = er.async_get(hass).async_get_entity_id("todo", DOMAIN, f"{entry.entry_id}_panier")
    lectures = auchan.calls.count("orders")
    # La liste « Panier Auchan » écrit avec le vrai `set_quantity` du cœur : son faux est celui du module `todo`.
    from unittest.mock import patch

    from custom_components.auchan_drive.core.models import UpdateResult

    def vider(client, product_id, offer_id, quantity, *, seller_id=None, expected=None):
        auchan.call("set_quantity", client.transport)
        return UpdateResult(requested=0, cart=panier_vide(), line=None)

    with patch("custom_components.auchan_drive.todo.set_quantity", side_effect=vider):
        uids = [line.line_id for line in entry.runtime_data.cart.data.lines]
        await hass.services.async_call(
            "todo", "remove_item", {"item": uids}, target={"entity_id": panier}, blocking=True
        )
        await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.runtime_data.memoire.attente_commande is None
    assert auchan.calls.count("orders") == lectures


async def test_echec_de_lecture_garde_l_attente(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    auchan.errors["orders"] = NetworkError("x")

    await _site(hass, auchan, entry, panier_vide())

    runtime = entry.runtime_data
    assert runtime.cart.last_update_success  # le coordinateur du panier n'en souffre pas
    assert runtime.memoire.attente_commande is not None
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}

    # Historique lisible ensuite, avec une commande : la liste est vidée de ses cochés.
    del auchan.errors["orders"]
    await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10", jour=aujourd_hui())]))
    assert await _statuts(hass) == {"Farine": "needs_action"}


async def test_session_perdue_pendant_la_lecture(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    auchan.errors_once["orders"] = NotAuthenticated()
    auchan.errors["keep_alive"] = NotAuthenticated()

    await _site(hass, auchan, entry, panier_vide())

    assert entry.runtime_data.memoire.attente_commande is not None
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}


# --- base des commandes ---------------------------------------------------------------------------------------------


async def test_base_des_commandes_fusionnee_a_chaque_chargement(hass: HomeAssistant, auchan, liste):
    auchan.results["orders"] = historique_du_site()
    entry = await _charge_avec_liste(hass, auchan)

    assert auchan.calls.count("orders") == 1
    assert entry.runtime_data.memoire.commandes_vues == ["AROM-000000001", "AROM-000000002", "AROM-000000003"]

    auchan.results["orders"] = OrderHistory([commande("AROM-000000003"), commande("AROM-20")])
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert auchan.calls.count("orders") == 2  # relue à chaque chargement, fusionnée (rien n'est oublié)
    assert entry.runtime_data.memoire.commandes_vues == [
        "AROM-000000001",
        "AROM-000000002",
        "AROM-000000003",
        "AROM-20",
    ]


async def test_base_illisible_le_chargement_continue(hass: HomeAssistant, auchan, liste):
    from homeassistant import config_entries

    auchan.errors["orders"] = NetworkError("x")
    entry = await _charge_avec_liste(hass, auchan)

    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert entry.runtime_data.memoire.commandes_vues is None


async def test_sans_base_rien_n_est_supprime(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.errors["orders"] = NetworkError("x")
    entry, _ = await _avec_un_envoi(hass, auchan)
    del auchan.errors["orders"]

    await _site(hass, auchan, entry, panier_vide(), historique_du_site())

    # Impossible de dire quelle commande est nouvelle : base posée, tout reste coché, maintenant et ensuite.
    memoire = entry.runtime_data.memoire
    assert memoire.commandes_vues == ["AROM-000000001", "AROM-000000002", "AROM-000000003"]
    assert memoire.attente_commande is None
    await _site(hass, auchan, entry, panier_vide())
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}


async def test_pas_de_suivi_sans_liste_de_courses(hass: HomeAssistant, auchan):
    from custom_components.auchan_drive.const import OPT_FAVORITES_LIST

    from .test_correspondances import FAVORIS

    auchan.results["cart"] = panier_du_site()
    entry = await _charge_avec_liste(hass, auchan, options={OPT_FAVORITES_LIST: FAVORIS})

    await _site(hass, auchan, entry, panier_vide())

    assert "orders" not in auchan.calls
    assert entry.runtime_data.memoire.attente_commande is None


# --- commande passée pendant une coupure, ou suivie d'un nouveau panier ---------------------------------------------


async def test_commande_pendant_une_session_perdue(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    assert entry.runtime_data.memoire.dernier_panier_non_vide == aujourd_hui().isoformat()
    lectures = auchan.calls.count("orders")

    # Session perdue ; commande passée sur le site ; ré-authentification : l'entrée est rechargée, panier vide.
    auchan.results["cart"] = panier_vide()
    auchan.results["orders"] = OrderHistory([commande("AROM-10", jour=aujourd_hui())])
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    memoire = entry.runtime_data.memoire
    assert memoire.attente_commande is not None  # attente posée au chargement
    assert auchan.calls.count("orders") == lectures  # base non lue : la commande n'y entre pas
    assert memoire.commandes_vues == []

    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == {"Farine": "needs_action"}
    assert memoire.commandes_vues == ["AROM-10"]
    assert memoire.attente_commande is None


@pytest.mark.parametrize(("ecart", "supprime"), [(3, True), (4, False)])
async def test_fenetre_depuis_le_dernier_panier_non_vide(
    hass: HomeAssistant, auchan, liste, ecritures, hass_storage, ecart, supprime
):
    # HA arrêté deux jours ; panier vu non vide pour la dernière fois avant-hier : fenêtre = la veille d'avant-hier.
    lait = await _ajouter(hass, "Lait", coche=True)
    lien = {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "libelle": "Lait", "coche_par_nous": True}
    memoire = {
        "liens": {lait: lien},
        "souvenirs": {},
        "commandes_vues": [],
        "dernier_panier_non_vide": (aujourd_hui() - timedelta(days=2)).isoformat(),
        "liste_suivie": LISTE,
    }
    auchan.results["cart"] = panier_vide()
    auchan.results["orders"] = OrderHistory([commande("AROM-10", jour=aujourd_hui() - timedelta(days=ecart))])
    entry = await _charge_avec_liste(hass, auchan, memoire=memoire, storage=hass_storage)
    assert "orders" not in auchan.calls

    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == ({} if supprime else {"Lait": "completed"})


async def test_dernier_panier_non_vide_ecrit_au_changement(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    memoire = entry.runtime_data.memoire

    await hass.services.async_call(
        DOMAIN, "regler_quantite", {"product_id": DEMI_ECREME, "offer_id": DEMI_ECREME_OFFRE, "quantite": 0}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert memoire.dernier_panier_non_vide == aujourd_hui().isoformat()

    # Vidé par HA : rien n'est attendu, et le dernier panier vu est vide.
    await hass.services.async_call(
        DOMAIN, "regler_quantite", {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "quantite": 0}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert memoire.dernier_panier_non_vide is None
    assert memoire.attente_commande is None


async def test_commande_puis_nouveau_panier_en_moins_de_10_min(hass: HomeAssistant, auchan, liste, ecritures):
    entry, lait = await _avec_un_envoi(hass, auchan)
    demi = await _ajouter(hass, "Demi-écrémé")
    await envoyer(hass, demi, product_id=DEMI_ECREME, offer_id=DEMI_ECREME_OFFRE)
    lectures = auchan.calls.count("orders")

    # Commande passée, puis nouveau panier commencé (le demi-écrémé seulement) avant la lecture suivante.
    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id == DEMI_ECREME]
    await _site(hass, auchan, entry, cart, OrderHistory([commande("AROM-10", jour=aujourd_hui())]))

    assert await _statuts(hass) == {"Demi-écrémé": "completed", "Farine": "needs_action"}
    memoire = entry.runtime_data.memoire
    assert lait not in memoire.liens
    assert demi in memoire.liens  # produit au nouveau panier : épargné
    assert memoire.commandes_vues == ["AROM-10"]
    assert memoire.attente_commande is None
    assert auchan.calls.count("orders") == lectures + 1


async def test_une_seule_lecture_par_mise_a_jour(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    await _site(hass, auchan, entry, panier_vide(), OrderHistory([]))
    _vieillir(entry, 61)
    lectures = auchan.calls.count("orders")

    # Fin de l'attente (vidage à la main) et produit lié hors du nouveau panier : une seule lecture.
    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id != VITAVIE_PRODUIT]
    await _site(hass, auchan, entry, cart)

    assert auchan.calls.count("orders") == lectures + 1
    assert (await _statuts(hass))["Lait"] == "needs_action"


# --- liste illisible ou qui refuse ----------------------------------------------------------------------------------


async def test_liste_illisible_pendant_l_attente_aucune_requete(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    lectures = auchan.calls.count("orders")
    hass.states.async_set(LISTE, STATE_UNAVAILABLE)
    memoire = entry.runtime_data.memoire

    await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10", jour=aujourd_hui())]))
    assert memoire.attente_commande is not None
    assert auchan.calls.count("orders") == lectures  # liste illisible : aucune requête

    memoire.attente_commande = (dt_util.utcnow() - timedelta(hours=25)).timestamp()
    await _site(hass, auchan, entry, panier_vide())

    assert memoire.attente_commande is None  # borne de 24 h
    assert auchan.calls.count("orders") == lectures


async def test_suppression_refusee_borne_de_24_h(hass: HomeAssistant, auchan, liste, ecritures):
    entry, _ = await _avec_un_envoi(hass, auchan)
    memoire = entry.runtime_data.memoire

    with patch(SUPPRESSION, side_effect=HomeAssistantError("refus")):
        await _site(hass, auchan, entry, panier_vide(), OrderHistory([commande("AROM-10", jour=aujourd_hui())]))
        assert memoire.attente_commande is not None  # nouvel essai à la prochaine lecture du panier

        memoire.attente_commande = (dt_util.utcnow() - timedelta(hours=25)).timestamp()
        await _site(hass, auchan, entry, panier_vide())
        assert memoire.attente_commande is None
        assert "AROM-10" in memoire.commandes_vues
        lectures = auchan.calls.count("orders")

        await _site(hass, auchan, entry, panier_vide())

    assert auchan.calls.count("orders") == lectures  # plus de lecture sans fin
    assert await _statuts(hass) == {"Lait": "completed", "Beurre": "completed", "Farine": "needs_action"}


async def test_suppression_refusee_apres_un_nouveau_panier(hass: HomeAssistant, auchan, liste, ecritures):
    entry, lait = await _avec_un_envoi(hass, auchan)
    cart = panier_du_site()
    cart.lines = [line for line in cart.lines if line.product_id != VITAVIE_PRODUIT]

    with patch(SUPPRESSION, side_effect=HomeAssistantError("refus")):
        await _site(hass, auchan, entry, cart, OrderHistory([commande("AROM-10", jour=aujourd_hui())]))
    lectures = auchan.calls.count("orders")
    await _site(hass, auchan, entry, panier_du_site())
    await _site(hass, auchan, entry, cart)

    memoire = entry.runtime_data.memoire
    assert "AROM-10" in memoire.commandes_vues
    assert memoire.liens[lait]["coche_par_nous"] is False  # commande prouvée : laissé coché
    assert auchan.calls.count("orders") == lectures
    assert (await _statuts(hass))["Lait"] == "completed"


async def test_liste_vide_transitoire_liens_gardes(hass: HomeAssistant, auchan, liste, ecritures):
    entry, lait = await _avec_un_envoi(hass, auchan)

    with patch("custom_components.auchan_drive.suivi.async_lire_liste", return_value=[]):
        await _site(hass, auchan, entry, panier_du_site())

    assert lait in entry.runtime_data.memoire.liens


# --- déchargement ---------------------------------------------------------------------------------------------------


async def test_memoire_fermee_apres_le_dechargement(hass: HomeAssistant, auchan, liste, ecritures, hass_storage):
    entry, lait = await _avec_un_envoi(hass, auchan)
    ancienne = entry.runtime_data.memoire
    cle = f"{DOMAIN}.{entry.entry_id}"

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert lait in hass_storage[cle]["data"]["liens"]  # écrite au déchargement

    ancienne.liens.clear()
    ancienne.async_save()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await hass.async_block_till_done()

    assert lait in hass_storage[cle]["data"]["liens"]  # l'ancienne instance n'écrit plus rien


# --- liste de courses retirée ou changée ----------------------------------------------------------------------------


async def test_liste_retiree_commande_puis_liste_remise(hass: HomeAssistant, auchan, liste, ecritures):
    from custom_components.auchan_drive.const import OPT_FAVORITES_LIST, OPT_SHOPPING_LIST

    from .test_correspondances import FAVORIS

    entry, _ = await _avec_un_envoi(hass, auchan)
    # Liste retirée des réglages ; commande passée ensuite (panier vide).
    hass.config_entries.async_update_entry(entry, options={OPT_FAVORITES_LIST: FAVORIS})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    memoire = entry.runtime_data.memoire
    assert memoire.dernier_panier_non_vide is None
    assert memoire.attente_commande is None

    auchan.results["cart"] = panier_vide()
    auchan.results["orders"] = OrderHistory([commande("AROM-10", jour=aujourd_hui())])
    # Liste remise : la commande entre dans la base, rien n'est attendu.
    hass.config_entries.async_update_entry(entry, options={OPT_SHOPPING_LIST: LISTE, OPT_FAVORITES_LIST: FAVORIS})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    memoire = entry.runtime_data.memoire
    assert memoire.attente_commande is None
    assert memoire.commandes_vues == ["AROM-10"]

    await _site(hass, auchan, entry, panier_vide())
    # Rien supprimé ; « Lait » (coché par l'intégration, hors du panier) redevient simplement à faire.
    assert await _statuts(hass) == {"Lait": "needs_action", "Beurre": "completed", "Farine": "needs_action"}


async def test_liste_changee_pour_une_autre_entite(hass: HomeAssistant, auchan, liste, ecritures, hass_storage):
    lait = await _ajouter(hass, "Lait", coche=True)
    lien = {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "libelle": "Lait", "coche_par_nous": True}
    memoire = {
        "liens": {lait: lien},
        "souvenirs": {},
        "commandes_vues": [],
        "dernier_panier_non_vide": aujourd_hui().isoformat(),
        "liste_suivie": "todo.autre_liste",
    }
    auchan.results["cart"] = panier_vide()
    auchan.results["orders"] = OrderHistory([commande("AROM-10", jour=aujourd_hui())])
    entry = await _charge_avec_liste(hass, auchan, memoire=memoire, storage=hass_storage)

    memoire = entry.runtime_data.memoire
    assert memoire.attente_commande is None
    assert memoire.commandes_vues == ["AROM-10"]  # base lue et fusionnée
    assert memoire.liste_suivie == LISTE

    await _site(hass, auchan, entry, panier_vide())
    assert await _statuts(hass) == {"Lait": "needs_action"}  # rien supprimé (simple suivi : hors du panier)


async def test_fenetre_plafonnee_a_10_jours(hass: HomeAssistant, auchan, liste, ecritures, hass_storage):
    lait = await _ajouter(hass, "Lait", coche=True)
    lien = {"product_id": VITAVIE_PRODUIT, "offer_id": VITAVIE_OFFRE, "libelle": "Lait", "coche_par_nous": True}
    memoire = {
        "liens": {lait: lien},
        "souvenirs": {},
        "commandes_vues": [],
        "dernier_panier_non_vide": (aujourd_hui() - timedelta(days=30)).isoformat(),
        "liste_suivie": LISTE,
    }
    auchan.results["cart"] = panier_vide()
    auchan.results["orders"] = OrderHistory([commande("AROM-10", jour=aujourd_hui() - timedelta(days=11))])
    entry = await _charge_avec_liste(hass, auchan, memoire=memoire, storage=hass_storage)

    await _site(hass, auchan, entry, panier_vide())

    assert await _statuts(hass) == {"Lait": "completed"}

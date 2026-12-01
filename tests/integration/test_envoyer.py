"""Action `auchan_drive.envoyer` : article de la liste de courses HA → panier Auchan, lien, souvenir, article coché.

La liste de courses est une vraie liste `todo` (`shopping_list`, en mémoire) ; Auchan est le faux client des tests des
coordinateurs, et l'écriture (`set_quantity`) un faux qui passe par lui (compteur de requêtes).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from custom_components.auchan_drive.const import DOMAIN, OPT_FAVORITES_LIST
from custom_components.auchan_drive.core.cart_service import current_quantity
from custom_components.auchan_drive.core.errors import CartChanged
from custom_components.auchan_drive.core.matching import normalize_label
from custom_components.auchan_drive.core.models import Cart, Money, UpdateResult
from custom_components.auchan_drive.core.parsing import parse_cart

from .test_correspondances import (
    BAGUETTE,
    FAVORIS,
    LISTE,
    VITAVIE_OFFRE,
    VITAVIE_PRODUIT,
    _ajouter,
    _articles_de_la_liste,
    _capteur,
    _charge_avec_liste,
    _deux_laits,
)

FIXTURES = Path(__file__).parent.parent / "fixtures"
SERVICES = "custom_components.auchan_drive.services"
BAGUETTE_OFFRE = "a90bc102-2d5c-518c-97a1-f1f178fc99ad"
NOUVEAU_PRODUIT = "11111111-2222-3333-4444-555555555555"
NOUVELLE_OFFRE = "66666666-7777-8888-9999-000000000000"


def panier_du_site() -> Cart:
    """Panier de la fixture (deux laits, dont Vita'Vie), objet neuf."""
    return parse_cart(json.loads((FIXTURES / "cart.json").read_text(encoding="utf-8")))


def panier_vide() -> Cart:
    return Cart(cart_id="panier", version=1, lines=[], total=Money(0))


@pytest.fixture
def ecritures(auchan):
    """Faux `set_quantity` : une « requête » ; quantité CIBLE de la ligne (ajoutée si absente), panier neuf à chaque
    écriture (jamais modifié sur place : le suivi compare l'ancien et le nouveau). Quantité attendue différente →
    `CartChanged`, rien d'écrit."""
    appels: list[tuple[str, str, int, str | None]] = []
    modele = panier_du_site().lines[0]

    def faux_set_quantity(client, product_id, offer_id, quantity, *, seller_id=None, expected=None):
        auchan.call("set_quantity", client.transport)
        cart: Cart = auchan.results["cart"]
        if expected is not None and current_quantity(cart.line_for(product_id)) != expected:
            raise CartChanged
        appels.append((product_id, offer_id, quantity, seller_id))
        lignes = list(cart.lines)
        if cart.line_for(product_id) is None:
            lignes.append(
                replace(modele, line_id=f"ligne-{product_id}", product_id=product_id, offer_id=offer_id, name="Nouveau")
            )
        lignes = [
            replace(line, desired=quantity, actual=quantity) if line.product_id == product_id else line
            for line in lignes
        ]
        ecrit = replace(cart, lines=[line for line in lignes if line.desired > 0])
        auchan.results["cart"] = ecrit
        return UpdateResult(requested=quantity, cart=ecrit, line=ecrit.line_for(product_id))

    with patch(f"{SERVICES}.set_quantity", side_effect=faux_set_quantity):
        yield appels


async def envoyer(hass: HomeAssistant, uid: str, **donnees) -> None:
    await hass.services.async_call(DOMAIN, "envoyer", {"uid": uid, **donnees}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def statut(hass: HomeAssistant, uid: str) -> str:
    return next(i["status"] for i in await _articles_de_la_liste(hass) if i["uid"] == uid)


# --- description de l'action ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("fichier", ["strings.json", "translations/fr.json", "translations/en.json"])
def test_traductions_de_envoyer(fichier):
    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    traductions = json.loads((racine / fichier).read_text(encoding="utf-8"))

    assert {"liste_indisponible", "article_introuvable", "choix_necessaire"} <= set(traductions["exceptions"])
    assert set(traductions["services"]["envoyer"]["fields"]) == {"config_entry_id", "uid", "product_id", "offer_id"}


def test_services_yaml_envoyer():
    from homeassistant.util.yaml import load_yaml

    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    champs = load_yaml(racine / "services.yaml")["envoyer"]["fields"]

    assert set(champs) == {"config_entry_id", "uid", "product_id", "offer_id"}
    assert champs["uid"]["required"] is True
    assert not champs["product_id"].get("required", False)


async def test_produit_sans_offre_refuse(hass: HomeAssistant, auchan, liste, ecritures):
    import voluptuous as vol

    await _charge_avec_liste(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(vol.Invalid):
        await envoyer(hass, "u", product_id=NOUVEAU_PRODUIT)

    assert auchan.calls == avant


# --- envoi ------------------------------------------------------------------------------------------------------------


async def test_envoyer_favori_direct(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    uid = await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan)
    assert _capteur(hass, entry).attributes["articles"][0]["etat"] == "favori"

    await envoyer(hass, uid)

    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]
    runtime = entry.runtime_data
    assert runtime.cart.data.line_for(BAGUETTE).desired == 1  # panier mis à jour depuis la réponse
    assert runtime.memoire.liens[uid] == {
        "product_id": BAGUETTE,
        "offer_id": BAGUETTE_OFFRE,
        "libelle": "Du pain",
        "coche_par_nous": True,
    }
    souvenir = runtime.memoire.souvenirs[normalize_label("Du pain")]
    assert souvenir["product_id"] == BAGUETTE
    assert souvenir["offer_id"] == BAGUETTE_OFFRE
    assert souvenir["nom"] == "Baguette la mie dinette"
    assert souvenir["image"].endswith("?width=160&format=jpg")
    assert await statut(hass, uid) == "completed"
    (article,) = _capteur(hass, entry).attributes["articles"]
    assert article["etat"] == "panier"


async def test_envoyer_produit_choisi(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    uid = await _ajouter(hass, "Papier toilette")
    entry = await _charge_avec_liste(hass, auchan)

    await envoyer(hass, uid, product_id=NOUVEAU_PRODUIT, offer_id=NOUVELLE_OFFRE)

    assert ecritures == [(NOUVEAU_PRODUIT, NOUVELLE_OFFRE, 1, "vendeur")]
    memoire = entry.runtime_data.memoire
    assert memoire.liens[uid]["product_id"] == NOUVEAU_PRODUIT
    # Produit hors favoris : nom de la ligne du panier écrit.
    assert memoire.souvenirs["papier toilette"]["nom"] == "Nouveau"
    assert await statut(hass, uid) == "completed"


async def test_envoyer_deja_au_panier(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_du_site()
    uid = await _ajouter(hass, "Lait")
    entry = await _charge_avec_liste(hass, auchan)

    await envoyer(hass, uid, product_id=VITAVIE_PRODUIT, offer_id=VITAVIE_OFFRE)

    assert ecritures == []  # ni 2e ligne ni hausse : `max(actuelle, 1)`
    cart = entry.runtime_data.cart.data
    assert len(cart.lines) == 2
    assert cart.line_for(VITAVIE_PRODUIT).desired == 1
    assert entry.runtime_data.memoire.liens[uid]["product_id"] == VITAVIE_PRODUIT
    assert await statut(hass, uid) == "completed"


async def test_choix_necessaire_sans_requete(hass: HomeAssistant, auchan, liste, ecritures):
    uid = await _ajouter(hass, "2 laits")
    entry = await _charge_avec_liste(hass, auchan, favoris=_deux_laits())
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as err:
        await envoyer(hass, uid)

    assert err.value.translation_key == "choix_necessaire"
    assert auchan.calls == avant
    assert entry.runtime_data.memoire.liens == {}
    assert await statut(hass, uid) == "needs_action"


async def test_article_introuvable(hass: HomeAssistant, auchan, liste, ecritures):
    await _charge_avec_liste(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as err:
        await envoyer(hass, "uid-inconnu")

    assert err.value.translation_key == "article_introuvable"
    assert auchan.calls == avant


async def test_envoyer_liste_indisponible(hass: HomeAssistant, auchan, liste, ecritures):
    uid = await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan)
    hass.states.async_set(LISTE, STATE_UNAVAILABLE)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _capteur(hass, entry).state == STATE_UNKNOWN
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as err:
        await envoyer(hass, uid)

    assert err.value.translation_key == "liste_indisponible"
    assert auchan.calls == avant  # aucune écriture au panier, aucune lecture
    assert ecritures == []


async def test_envoyer_sans_liste_de_courses(hass: HomeAssistant, auchan, ecritures):
    await _charge_avec_liste(hass, auchan, options={OPT_FAVORITES_LIST: FAVORIS})
    avant = list(auchan.calls)

    with pytest.raises(ServiceValidationError) as err:
        await envoyer(hass, "uid")

    assert err.value.translation_key == "liste_indisponible"
    assert auchan.calls == avant
    assert ecritures == []


async def test_deux_articles_meme_produit(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    pain = await _ajouter(hass, "Du pain")
    baguette = await _ajouter(hass, "Baguette")
    entry = await _charge_avec_liste(hass, auchan)

    await envoyer(hass, pain)
    await envoyer(hass, baguette)

    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]  # une seule ligne, quantité 1
    assert entry.runtime_data.cart.data.line_for(BAGUETTE).desired == 1
    liens = entry.runtime_data.memoire.liens
    assert {liens[pain]["product_id"], liens[baguette]["product_id"]} == {BAGUETTE}
    assert [await statut(hass, pain), await statut(hass, baguette)] == ["completed", "completed"]

    # Le produit sort du panier (action de HA) : les deux articles redeviennent à faire.
    await hass.services.async_call(
        DOMAIN, "regler_quantite", {"product_id": BAGUETTE, "offer_id": BAGUETTE_OFFRE, "quantite": 0}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert [await statut(hass, pain), await statut(hass, baguette)] == ["needs_action", "needs_action"]
    assert not liens[pain]["coche_par_nous"]
    assert not liens[baguette]["coche_par_nous"]


async def test_aucun_souvenir_sous_une_cle_vide(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    uid = await _ajouter(hass, "Les")  # un article seul : libellé normalisé vide
    entry = await _charge_avec_liste(hass, auchan)

    await envoyer(hass, uid, product_id=NOUVEAU_PRODUIT, offer_id=NOUVELLE_OFFRE)

    memoire = entry.runtime_data.memoire
    assert memoire.souvenirs == {}
    assert memoire.liens[uid]["product_id"] == NOUVEAU_PRODUIT  # le lien reste


async def test_envoyer_article_coche_a_la_main(hass: HomeAssistant, auchan, liste, ecritures):
    auchan.results["cart"] = panier_vide()
    uid = await _ajouter(hass, "Du pain", coche=True)
    entry = await _charge_avec_liste(hass, auchan)

    await envoyer(hass, uid)

    assert ecritures == [(BAGUETTE, BAGUETTE_OFFRE, 1, "vendeur")]
    assert entry.runtime_data.memoire.liens[uid]["coche_par_nous"] is False  # coché à la main : jamais décoché


async def test_envoyer_echec_panier(hass: HomeAssistant, auchan, liste, ecritures):
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.auchan_drive.core.errors import NetworkError

    auchan.results["cart"] = panier_vide()
    uid = await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan)
    auchan.errors["set_quantity"] = NetworkError("x")

    with pytest.raises(HomeAssistantError) as err:
        await envoyer(hass, uid)

    assert err.value.translation_key == "echec_panier"
    assert entry.runtime_data.memoire.liens == {}
    assert await statut(hass, uid) == "needs_action"


async def test_memoire_persistee_apres_rechargement(hass: HomeAssistant, auchan, liste, ecritures, hass_storage):
    auchan.results["cart"] = panier_vide()
    uid = await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan)
    await envoyer(hass, uid)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert entry.state is config_entries.ConfigEntryState.LOADED
    memoire = entry.runtime_data.memoire
    assert memoire.liens[uid]["product_id"] == BAGUETTE
    assert memoire.souvenirs[normalize_label("Du pain")]["product_id"] == BAGUETTE
    assert hass_storage[f"{DOMAIN}.{entry.entry_id}"]["data"]["liens"][uid]["product_id"] == BAGUETTE


async def test_article_coche_a_la_main_pendant_l_ecriture(hass: HomeAssistant, auchan, liste):
    """L'état de l'article est relu juste avant de cocher : coché à la main entre-temps → pas `coche_par_nous`."""
    import asyncio

    auchan.results["cart"] = panier_vide()
    uid = await _ajouter(hass, "Du pain")
    entry = await _charge_avec_liste(hass, auchan)
    modele = panier_du_site().lines[0]

    def ecrire_et_cocher_a_la_main(client, product_id, offer_id, quantity, *, seller_id=None, expected=None):
        # Pendant la requête (exécuteur), quelqu'un coche l'article dans la liste.
        asyncio.run_coroutine_threadsafe(
            hass.services.async_call(
                "todo", "update_item", {"item": uid, "status": "completed"}, target={"entity_id": LISTE}, blocking=True
            ),
            hass.loop,
        ).result()
        ligne = replace(modele, line_id="l", product_id=product_id, offer_id=offer_id, desired=1, actual=1)
        cart = replace(panier_vide(), lines=[ligne])
        auchan.results["cart"] = cart
        return UpdateResult(requested=1, cart=cart, line=ligne)

    with patch(f"{SERVICES}.set_quantity", side_effect=ecrire_et_cocher_a_la_main):
        await envoyer(hass, uid)

    assert await statut(hass, uid) == "completed"
    assert entry.runtime_data.memoire.liens[uid]["coche_par_nous"] is False

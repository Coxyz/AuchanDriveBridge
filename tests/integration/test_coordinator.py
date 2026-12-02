"""Coordinateurs, verrou unique, entretien de session et blocage DataDome (client Auchan simulé).

Le faux client compte chaque « requête » (appel d'une méthode du cœur) : un test DataDome vérifie qu'aucune ne part
plus après le blocage. Le faux client tourne dans l'exécuteur, comme le vrai.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.auchan_drive.const import (
    CART_INTERVAL,
    CONF_COOKIES,
    CONF_USER_AGENT,
    DOMAIN,
    KEEPALIVE_INTERVAL,
    KEEPALIVE_MIN_REMAINING,
)
from custom_components.auchan_drive.core.errors import (
    ApiError,
    DataDomeChallenge,
    NetworkError,
    NotAuthenticated,
    SchemaChanged,
)
from custom_components.auchan_drive.core.models import Cart, Loyalty, Money, NextSlot, OrderHistory, StoreContext
from custom_components.auchan_drive.core.transport import DEFAULT_UA

INIT = "custom_components.auchan_drive"

COOKIES = [
    {"name": "connect.sid", "value": "s%3Aancien", "domain": "www.auchan.fr", "path": "/", "expires": 1, "secure": True}
]
# Lien du challenge DataDome : il porte un identifiant du client, il ne doit apparaître nulle part.
URL_SECRETE = "https://geo.captcha-delivery.com/captcha/?initialCid=secret-datadome-xyz&referer=secret"
ISSUE_ID = "datadome_{}"
LOYALTY = Loyalty(Money(150), None, None, None, None, None, None, None)
STORE = StoreContext("vendeur", "123", "Drive Exemple", ["PICK_UP"], "1 rue de l'Exemple, 75000 Paris")


class FauxTransport:
    """Cookies en mémoire, comme `HttpTransport` ; `keep_alive` peut les renouveler."""

    def __init__(self, cookies=None, user_agent=DEFAULT_UA, pacer=None):
        self.cookies = copy.deepcopy(cookies or [])
        self.user_agent = user_agent
        self.pacer = pacer
        self.closed = 0

    def export_cookies(self):
        return copy.deepcopy(self.cookies)

    def close(self):
        self.closed += 1


class FauxAuchan:
    """État partagé des faux clients : réponses, erreurs à lever, compteurs, chevauchements."""

    def __init__(self):
        self.calls: list[str] = []
        self.kwargs: dict[str, dict] = {}  # arguments nommés du dernier appel, par nom
        self.args: dict[str, tuple] = {}  # arguments positionnels du dernier appel, par nom
        self.errors: dict[str, Exception] = {}
        self.errors_once: dict[str, Exception] = {}  # levée au prochain appel seulement
        self.renew_cookie: str | None = None  # nouvelle valeur de connect.sid au prochain keep_alive
        self.delay = 0.0
        self.results: dict[str, object] = {}  # résultat à renvoyer à la place du résultat par défaut
        self.transports: list[FauxTransport] = []
        self._guard = threading.Lock()
        self.in_flight = 0
        self.max_in_flight = 0

    def call(self, name: str, transport: FauxTransport):
        with self._guard:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.calls.append(name)
        try:
            if self.delay:
                time.sleep(self.delay)
            if name in self.errors_once:
                raise self.errors_once.pop(name)
            if name in self.errors:
                raise self.errors[name]
            if name == "keep_alive" and self.renew_cookie:
                transport.cookies = [{**COOKIES[0], "value": self.renew_cookie}]
        finally:
            with self._guard:
                self.in_flight -= 1


def _client(auchan: FauxAuchan, transport: FauxTransport):
    def methode(name, result=None):
        def f(*args, **kwargs):
            auchan.kwargs[name] = kwargs
            auchan.args[name] = args
            auchan.call(name, transport)
            return auchan.results.get(name, result)

        return f

    return SimpleNamespace(
        transport=transport,
        session=SimpleNamespace(keep_alive=methode("keep_alive", 2_000_000_000)),
        account=SimpleNamespace(
            store=methode("store", STORE),
            loyalty=methode("loyalty", LOYALTY),
            next_slot=methode("next_slot", NextSlot(text="Dès demain 10h", starts_at=None)),
        ),
        cart=SimpleNamespace(get=methode("cart", Cart(cart_id="panier", version=1, lines=[], total=Money(0)))),
        catalog=SimpleNamespace(
            search=methode("search", []),
            product_reference=methode("product_reference"),
            detail=methode("detail"),
        ),
        lists=SimpleNamespace(
            lists=methode("lists", []),
            products=methode("list_products", []),
            add_product=methode("list_add"),
            frequent_products=methode("frequent_products", []),
        ),
        orders=SimpleNamespace(recent=methode("orders", OrderHistory([]))),
    )


@pytest.fixture
def auchan():
    faux = FauxAuchan()

    def nouveau_transport(*args, **kwargs):
        t = FauxTransport(*args, **kwargs)
        faux.transports.append(t)
        return t

    with (
        patch(f"{INIT}.HttpTransport", side_effect=nouveau_transport),
        patch(f"{INIT}.AuchanClient", side_effect=lambda t: _client(faux, t)),
    ):
        yield faux


def _entree(hass: HomeAssistant, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Auchan Drive",
        unique_id="0123456789abcdef",
        data={CONF_COOKIES: copy.deepcopy(COOKIES), CONF_USER_AGENT: DEFAULT_UA},
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


async def _charge(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    # Tâches de l'entrée comprises (recalcul des correspondances, suivi de la liste de courses).
    await hass.async_block_till_done(wait_background_tasks=True)


async def _charge_ok(hass: HomeAssistant, auchan: FauxAuchan) -> MockConfigEntry:
    entry = _entree(hass)
    await _charge(hass, entry)
    assert entry.state is config_entries.ConfigEntryState.LOADED
    return entry


def _flux_reauth(hass: HomeAssistant, entry: MockConfigEntry) -> list:
    return [
        f
        for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if f["context"]["source"] == config_entries.SOURCE_REAUTH and f["context"]["entry_id"] == entry.entry_id
    ]


async def _bloque(hass: HomeAssistant, auchan: FauxAuchan, entry: MockConfigEntry) -> None:
    auchan.errors["cart"] = DataDomeChallenge(403, URL_SECRETE)
    await entry.runtime_data.cart.async_refresh()
    await hass.async_block_till_done()


# ---------- chargement ----------


async def test_premier_rafraichissement_dans_l_ordre(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)

    # Entretien d'abord (premier rafraîchissement du panier), puis panier, fidélité, créneau : un par un.
    assert auchan.calls == ["keep_alive", "cart", "store", "loyalty", "next_slot"]
    runtime = entry.runtime_data
    assert runtime.cart.data.lines == []
    assert runtime.loyalty.data.balance == Money(150)
    assert runtime.slot.data.text == "Dès demain 10h"
    assert isinstance(runtime.lock, asyncio.Lock)
    assert auchan.transports[0].cookies == COOKIES
    assert auchan.transports[0].user_agent == DEFAULT_UA


async def test_dechargement_ferme_le_client(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)

    assert await hass.config_entries.async_unload(entry.entry_id)

    assert auchan.transports[0].closed == 1


async def test_echec_au_chargement_ferme_le_client(hass: HomeAssistant, auchan):
    auchan.errors["loyalty"] = NetworkError("réseau indisponible")
    entry = _entree(hass)

    await _charge(hass, entry)

    assert entry.state is config_entries.ConfigEntryState.SETUP_RETRY
    assert auchan.transports[0].closed == 1


async def test_un_seul_appel_a_la_fois(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    runtime = entry.runtime_data
    auchan.delay = 0.05
    auchan.max_in_flight = 0

    await asyncio.gather(runtime.cart.async_refresh(), runtime.loyalty.async_refresh(), runtime.slot.async_refresh())

    assert auchan.max_in_flight == 1
    assert {"cart", "loyalty", "next_slot"} <= set(auchan.calls[5:])


# ---------- session ----------


async def test_session_refusee_declenche_reauth(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["cart"] = NotAuthenticated("Session Auchan expirée")

    await entry.runtime_data.cart.async_refresh()
    await hass.async_block_till_done()

    assert len(_flux_reauth(hass, entry)) == 1
    assert not entry.runtime_data.cart.last_update_success


async def test_session_refusee_au_chargement_declenche_reauth(hass: HomeAssistant, auchan):
    auchan.errors["keep_alive"] = NotAuthenticated("Session Auchan expirée")
    entry = _entree(hass)

    await _charge(hass, entry)

    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    assert len(_flux_reauth(hass, entry)) == 1
    assert auchan.transports[0].closed == 1


async def test_entretien_renouvelle_si_moins_de_40_min(hass: HomeAssistant, auchan):
    """Le jeton dure ~35 min : avec un seuil de 40 min (entretien + panier), chaque entretien le renouvelle."""
    await _charge_ok(hass, auchan)

    assert KEEPALIVE_MIN_REMAINING == KEEPALIVE_INTERVAL + CART_INTERVAL
    assert auchan.kwargs["keep_alive"] == {"min_remaining": 2400}


async def test_lecture_refusee_rejouee_apres_un_entretien(hass: HomeAssistant, auchan):
    """Jeton expiré entre deux entretiens : un entretien, la lecture rejouée, et pas de ré-auth."""
    entry = await _charge_ok(hass, auchan)
    nb = len(auchan.calls)
    auchan.errors_once["next_slot"] = NotAuthenticated("jeton expiré")

    await entry.runtime_data.slot.async_refresh()
    await hass.async_block_till_done()

    assert auchan.calls[nb:] == ["next_slot", "keep_alive", "next_slot"]
    assert entry.runtime_data.slot.last_update_success
    assert _flux_reauth(hass, entry) == []
    assert not entry.runtime_data.auth_failed


async def test_lecture_toujours_refusee_apres_l_entretien_reauth(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    nb = len(auchan.calls)
    auchan.errors["next_slot"] = NotAuthenticated("session perdue")

    await entry.runtime_data.slot.async_refresh()
    await hass.async_block_till_done()

    assert auchan.calls[nb:] == ["next_slot", "keep_alive", "next_slot"]  # une seule nouvelle tentative
    assert len(_flux_reauth(hass, entry)) == 1


async def test_session_refusee_plus_aucune_requete(hass: HomeAssistant, auchan):
    """Après un refus de session, ni les autres coordinateurs ni la liste n'interrogent Auchan avant la ré-auth."""
    from homeassistant.exceptions import ConfigEntryAuthFailed

    from custom_components.auchan_drive.coordinator import run

    entry = await _charge_ok(hass, auchan)
    runtime = entry.runtime_data
    auchan.errors["cart"] = NotAuthenticated("Session Auchan expirée")
    await runtime.cart.async_refresh()
    await hass.async_block_till_done()
    del auchan.errors["cart"]
    nb = len(auchan.calls)

    for coordinator in (runtime.loyalty, runtime.slot, runtime.cart):
        assert coordinator.update_interval is None
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
    with pytest.raises(ConfigEntryAuthFailed):
        await run(hass, entry, lambda client: client.cart.get())  # une écriture de la liste passe par `run`
    await hass.async_block_till_done()

    assert len(auchan.calls) == nb
    assert len(_flux_reauth(hass, entry)) == 1


async def test_cookies_de_reauth_non_ecrases_par_une_lecture_en_vol(hass: HomeAssistant, auchan):
    """Une lecture en cours quand la ré-auth écrit les nouveaux cookies ne les remplace pas par les anciens."""
    entry = await _charge_ok(hass, auchan)
    runtime = entry.runtime_data
    auchan.delay = 0.05
    auchan.renew_cookie = "s%3Aancienne-session"
    runtime.last_keep_alive = None  # la lecture renouvelle (et exporte) les cookies de l'ancienne session
    nouveaux = [{**COOKIES[0], "value": "s%3Areauth"}]

    tache = hass.async_create_task(runtime.cart.async_refresh())
    await asyncio.sleep(0.02)
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_COOKIES: nouveaux})  # la ré-auth
    await tache

    assert entry.data[CONF_COOKIES] == nouveaux


async def test_l_entree_utilise_le_pacer_partage(hass: HomeAssistant, auchan):
    from custom_components.auchan_drive.coordinator import shared_pacer

    await _charge_ok(hass, auchan)

    assert auchan.transports[0].pacer is not None
    assert auchan.transports[0].pacer is shared_pacer(hass)


async def test_cookies_renouveles_persistes(hass: HomeAssistant, auchan):
    auchan.renew_cookie = "s%3Anouveau"
    entry = await _charge_ok(hass, auchan)

    assert entry.data[CONF_COOKIES] == [{**COOKIES[0], "value": "s%3Anouveau"}]
    assert entry.data[CONF_USER_AGENT] == DEFAULT_UA

    # Redémarrage : le nouveau client part des cookies renouvelés, sans ré-authentification.
    auchan.renew_cookie = None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert auchan.transports[1].cookies == [{**COOKIES[0], "value": "s%3Anouveau"}]
    assert _flux_reauth(hass, entry) == []


async def test_cookies_inchanges_aucune_ecriture(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)

    with patch.object(hass.config_entries, "async_update_entry", wraps=hass.config_entries.async_update_entry) as maj:
        await entry.runtime_data.cart.async_refresh()

    maj.assert_not_called()


async def test_keep_alive_pas_plus_d_une_fois_par_30_min(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    runtime = entry.runtime_data
    assert auchan.calls.count("keep_alive") == 1

    await runtime.cart.async_refresh()
    await runtime.cart.async_refresh()
    assert auchan.calls.count("keep_alive") == 1
    assert auchan.calls.count("cart") == 3

    # 30 minutes plus tard : un nouvel entretien, juste avant la lecture du panier.
    runtime.last_keep_alive -= KEEPALIVE_INTERVAL.total_seconds() + 1
    await runtime.cart.async_refresh()
    assert auchan.calls[-2:] == ["keep_alive", "cart"]
    assert auchan.calls.count("keep_alive") == 2


@pytest.mark.parametrize(
    "erreur",
    [
        NetworkError("réseau indisponible"),
        ApiError(500, "/cart", '{"email": "personne@example.invalid"}'),
        SchemaChanged("format changé", body="corps-secret"),
        RuntimeError("valeur-secrete"),
    ],
)
async def test_erreurs_passageres_sans_detail(hass: HomeAssistant, auchan, caplog, erreur):
    caplog.set_level(logging.DEBUG)
    entry = await _charge_ok(hass, auchan)
    auchan.errors["next_slot"] = erreur

    await entry.runtime_data.slot.async_refresh()

    coordinator = entry.runtime_data.slot
    assert not coordinator.last_update_success
    message = str(coordinator.last_exception)
    for secret in ("personne@example.invalid", "corps-secret", "valeur-secrete", "réseau indisponible"):
        assert secret not in message
        assert secret not in caplog.text
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert _flux_reauth(hass, entry) == []


@pytest.mark.parametrize(
    ("erreur", "cle"),
    [
        (NetworkError("réseau indisponible"), "injoignable"),
        (ApiError(500, "/cart", "{}"), "erreur_auchan"),
        (SchemaChanged("format changé"), "reponse_inattendue"),
        (RuntimeError("inattendue"), "erreur_inattendue"),
        (DataDomeChallenge(403, URL_SECRETE), "blocked"),
        (NotAuthenticated("session perdue"), "session_expiree"),
    ],
)
async def test_erreurs_traduites(hass: HomeAssistant, auchan, erreur, cle):
    """Messages d'erreur des coordinateurs : clés de traduction (`exceptions.*`), aucun texte en dur."""
    entry = await _charge_ok(hass, auchan)
    auchan.errors["next_slot"] = erreur

    await entry.runtime_data.slot.async_refresh()
    await hass.async_block_till_done()

    exc = entry.runtime_data.slot.last_exception
    assert exc.translation_domain == DOMAIN
    assert exc.translation_key == cle


CLES_EXCEPTIONS = [
    "blocked",
    "session_expiree",
    "injoignable",
    "erreur_auchan",
    "reponse_inattendue",
    "erreur_inattendue",
    "article_indisponible",
    "quantite_max_auchan",
    "aucun_drive",
]


@pytest.mark.parametrize("fichier", ["strings.json", "translations/fr.json", "translations/en.json"])
def test_cles_d_exceptions_traduites(fichier):
    import json
    from pathlib import Path

    racine = Path(__file__).parents[2] / "custom_components" / "auchan_drive"
    exceptions = json.loads((racine / fichier).read_text(encoding="utf-8"))["exceptions"]
    for cle in CLES_EXCEPTIONS:
        assert exceptions[cle]["message"], cle


# ---------- DataDome ----------


async def test_datadome_bloque_et_cree_un_probleme(hass: HomeAssistant, auchan, caplog):
    caplog.set_level(logging.DEBUG)
    entry = await _charge_ok(hass, auchan)

    await _bloque(hass, auchan, entry)

    assert entry.options["blocked"]
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID.format(entry.entry_id))
    assert issue is not None
    assert issue.is_fixable
    assert issue.severity is ir.IssueSeverity.ERROR
    assert issue.translation_key == "datadome"
    assert not entry.runtime_data.cart.last_update_success
    for coordinator in (entry.runtime_data.cart, entry.runtime_data.loyalty, entry.runtime_data.slot):
        assert coordinator.update_interval is None
    # Le lien du challenge n'apparaît nulle part.
    assert "secret" not in caplog.text
    assert "secret" not in repr(issue)
    assert "secret" not in str(entry.runtime_data.cart.last_exception)
    assert "secret" not in repr(dict(entry.options))


async def test_datadome_aucune_requete_ensuite(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    await _bloque(hass, auchan, entry)
    del auchan.errors["cart"]
    nb = len(auchan.calls)
    runtime = entry.runtime_data

    for coordinator in (runtime.cart, runtime.loyalty, runtime.slot):
        await coordinator.async_refresh()
        assert not coordinator.last_update_success

    assert len(auchan.calls) == nb


async def test_datadome_bloque_apres_redemarrage(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    await _bloque(hass, auchan, entry)
    del auchan.errors["cart"]
    nb = len(auchan.calls)
    # Redémarrage de HA : le problème n'est plus en mémoire, seules les options de l'entrée restent.
    ir.async_delete_issue(hass, DOMAIN, ISSUE_ID.format(entry.entry_id))

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    assert len(auchan.calls) == nb
    assert len(auchan.transports) == 1  # aucun nouveau client créé
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID.format(entry.entry_id)) is not None


async def test_datadome_deja_bloque_au_demarrage(hass: HomeAssistant, auchan):
    entry = _entree(hass, options={"blocked": "2026-11-30T10:00:00+00:00"})

    await _charge(hass, entry)

    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    assert auchan.calls == []
    assert auchan.transports == []
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID.format(entry.entry_id)) is not None


async def test_datadome_au_chargement_pas_de_nouvel_essai(hass: HomeAssistant, auchan):
    auchan.errors["cart"] = DataDomeChallenge(403, URL_SECRETE)
    entry = _entree(hass)

    await _charge(hass, entry)

    # Erreur définitive (pas de nouvel essai automatique qui toucherait Auchan), client fermé.
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    assert entry.options["blocked"]
    assert auchan.calls == ["keep_alive", "cart"]
    assert auchan.transports[0].closed == 1
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID.format(entry.entry_id)) is not None


async def test_datadome_reessayer_debloque(hass: HomeAssistant, auchan):
    from homeassistant.components.repairs import repairs_flow_manager

    assert await async_setup_component(hass, "repairs", {})
    entry = await _charge_ok(hass, auchan)
    await _bloque(hass, auchan, entry)
    del auchan.errors["cart"]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is config_entries.ConfigEntryState.SETUP_ERROR
    nb = len(auchan.calls)

    manager = repairs_flow_manager(hass)
    result = await manager.async_init(DOMAIN, context={"issue_id": ISSUE_ID.format(entry.entry_id)})
    assert result["type"] == "form"
    assert result["step_id"] == "confirm"
    assert len(auchan.calls) == nb  # rien ne part avant la validation

    result = await manager.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert "blocked" not in entry.options
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID.format(entry.entry_id)) is None
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert auchan.calls[nb:] == ["keep_alive", "cart", "store", "loyalty", "next_slot"]


# ---------- retrait, déchargement, cookies d'une entrée remplacée ----------


async def test_retrait_de_l_entree_supprime_le_probleme(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    await _bloque(hass, auchan, entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID.format(entry.entry_id)) is not None

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID.format(entry.entry_id)) is None


async def test_dechargement_attend_le_verrou_avant_de_fermer(hass: HomeAssistant, auchan):
    entry = await _charge_ok(hass, auchan)
    runtime = entry.runtime_data

    await runtime.lock.acquire()  # une requête est « en cours »
    tache = hass.async_create_task(hass.config_entries.async_unload(entry.entry_id))
    await asyncio.sleep(0.05)
    assert auchan.transports[0].closed == 0

    runtime.lock.release()
    assert await tache
    assert auchan.transports[0].closed == 1


async def test_cookies_ignores_si_l_entree_a_ete_remplacee(hass: HomeAssistant, auchan):
    auchan.renew_cookie = None
    entry = await _charge_ok(hass, auchan)
    runtime = entry.runtime_data
    auchan.delay = 0.05
    auchan.renew_cookie = "s%3Atardif"
    runtime.last_keep_alive = None  # le prochain rafraîchissement du panier renouvelle les cookies

    tache = hass.async_create_task(runtime.cart.async_refresh())
    await asyncio.sleep(0.02)
    entry.runtime_data = SimpleNamespace()  # rechargement : un autre runtime a pris la place
    await tache

    assert entry.data[CONF_COOKIES] == COOKIES  # rien d'écrit par l'ancien runtime


async def test_annulation_au_chargement_ferme_le_client(hass: HomeAssistant, auchan):
    auchan.delay = 0.2
    entry = _entree(hass)

    tache = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))
    await asyncio.sleep(0.05)
    tache.cancel()
    await asyncio.gather(tache, return_exceptions=True)
    await hass.async_block_till_done()

    assert auchan.transports[0].closed == 1

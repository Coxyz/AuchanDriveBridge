"""API : jeton, cache, erreurs et routes de lecture (TestClient, faux client Auchan, aucun réseau)."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from auchan_drive import config
from auchan_drive.api.app import create_app
from auchan_drive.api.cache import TTLCache
from auchan_drive.config import ApiSettings
from auchan_drive.domain.errors import ApiError, DataDomeChallenge, NetworkError, NotAuthenticated, SchemaChanged
from auchan_drive.worker import GatewayState
from tests.api.conftest import AUTH, AUTRE_JETON, JETON, flat_routes

# ---------- jeton ----------


def test_sans_jeton_401(env):
    r = env.client.get("/v1/cart")
    assert r.status_code == 401
    assert r.json()["error"] == "unauthorized"
    assert r.headers["www-authenticate"] == "Bearer"
    assert env.fake.cart.get_calls == 0


def test_mauvais_jeton_401(env):
    for header in (f"Bearer {'x' * 40}", f"Basic {JETON}", "Bearer", f"Bearer {JETON}x"):
        r = env.client.get("/v1/cart", headers={"Authorization": header})
        assert r.status_code == 401, header
        assert r.json()["error"] == "unauthorized"
    assert env.fake.cart.get_calls == 0


def test_chaque_jeton_configure_est_accepte(env):
    assert env.client.get("/v1/cart", headers=AUTH).status_code == 200
    assert env.client.get("/v1/cart", headers={"Authorization": f"Bearer {AUTRE_JETON}"}).status_code == 200


def test_health_sans_jeton(env):
    r = env.client.get("/v1/health")
    assert r.status_code == 200
    assert r.json() == {"state": "ok", "last_success": None}
    assert env.fake.session.ensure_calls == 0  # aucun appel à Auchan


def test_health_apres_lecture_donne_last_success(env):
    env.client.get("/v1/cart", headers=AUTH)
    body = env.client.get("/v1/health").json()
    assert set(body) == {"state", "last_success"}
    assert body["last_success"] is not None


def test_health_check_limite_a_une_fois_par_minute(env):
    assert env.client.get("/v1/health?check=1").json()["state"] == "ok"
    assert env.fake.session.ensure_calls == 1
    env.horloge.t += 30
    env.fake.session.authenticated = False
    assert env.client.get("/v1/health?check=1").json()["state"] == "ok"
    assert env.fake.session.ensure_calls == 1  # trop tôt : état courant, aucune requête
    env.horloge.t += 31
    assert env.client.get("/v1/health?check=1").json()["state"] == "waiting_human"
    assert env.fake.session.ensure_calls == 2


def test_documentation_publique_sans_donnees(env):
    # R15 : `/docs` et `/openapi.json` réactivés (schéma seulement), `/redoc` absent.
    assert env.client.get("/docs").status_code == 200
    assert env.client.get("/openapi.json").status_code == 200
    assert env.client.get("/redoc").status_code == 404
    assert env.fake.cart.get_calls == 0 and env.fake.session.ensure_calls == 0


# ---------- réglages ----------


def test_jeton_trop_court_refuse_au_demarrage(monkeypatch):
    monkeypatch.setenv("AUCHAN_API_TOKENS", f"{JETON},court")
    with pytest.raises(ValueError, match="32"):
        ApiSettings.from_env()


def test_sans_jeton_refuse_au_demarrage(monkeypatch):
    monkeypatch.delenv("AUCHAN_API_TOKENS", raising=False)
    with pytest.raises(ValueError):
        ApiSettings.from_env()
    monkeypatch.setenv("AUCHAN_API_TOKENS", " , ")
    with pytest.raises(ValueError):
        ApiSettings.from_env()


def test_from_env_plusieurs_jetons_et_reglages(monkeypatch):
    monkeypatch.setenv("AUCHAN_API_TOKENS", f" {JETON} , {AUTRE_JETON} ")
    monkeypatch.delenv("AUCHAN_API_PROFILE", raising=False)
    monkeypatch.delenv("AUCHAN_MAX_CART_CENTS", raising=False)
    s = ApiSettings.from_env()
    assert s.tokens == (JETON, AUTRE_JETON)
    assert (s.host, s.port, s.profile, s.max_cart_cents) == ("127.0.0.1", 8765, "default", 30000)
    monkeypatch.setenv("AUCHAN_API_PROFILE", "dev")
    monkeypatch.setenv("AUCHAN_MAX_CART_CENTS", "15000")
    s = ApiSettings.from_env()
    assert (s.profile, s.max_cart_cents) == ("dev", 15000)
    monkeypatch.setenv("AUCHAN_MAX_CART_CENTS", "beaucoup")
    with pytest.raises(ValueError):
        ApiSettings.from_env()


def test_construction_directe_validee():
    with pytest.raises(ValueError):
        ApiSettings(tokens=("court",))
    with pytest.raises(ValueError):
        ApiSettings(tokens=())


# ---------- lectures ----------


def test_cart_en_centimes(env):
    r = env.client.get("/v1/cart", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["stale"] is False
    assert body["total_cents"] == 210
    (line,) = body["lines"]
    assert line["product_id"] == "p1"
    assert line["unit_price_cents"] == 105
    assert line["total_cents"] == 210
    assert (line["desired"], line["actual"]) == (2, 2)


def test_search_mise_en_cache(env):
    r1 = env.client.get("/v1/products/search", params={"q": "Lait"}, headers=AUTH)
    r2 = env.client.get("/v1/products/search", params={"q": "  lait "}, headers=AUTH)
    assert r1.status_code == r2.status_code == 200
    assert env.fake.catalog.search_calls == ["Lait"]  # 2 appels → 1 seul vers Auchan
    body = r2.json()
    assert body["stale"] is False
    assert body["products"][0]["price_cents"] == 105
    assert body["products"][0]["reference"] == "C1001"


def test_search_cache_expire_apres_10_minutes(env):
    env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    env.horloge.t += 601
    env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    assert len(env.fake.catalog.search_calls) == 2


@pytest.mark.parametrize("q", ["a", "  a  ", "x" * 101])
def test_search_q_invalide_422(env, q):
    r = env.client.get("/v1/products/search", params={"q": q}, headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"
    assert "detail" in r.json()
    assert env.fake.catalog.search_calls == []


def test_search_sans_q_422(env):
    r = env.client.get("/v1/products/search", headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"


def test_produit(env):
    r = env.client.get("/v1/products/C123", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["price_cents"] == 105
    assert body["ean"] == "3000000000000"
    assert body["stale"] is False
    env.client.get("/v1/products/c123", headers=AUTH)
    assert env.fake.catalog.product_calls == ["C123"]  # référence normalisée, mise en cache


def test_produit_inconnu_404(env):
    r = env.client.get("/v1/products/C999", headers=AUTH)
    assert r.status_code == 404
    assert r.json()["error"] == "not_found"


@pytest.mark.parametrize("ref", ["123", "Cabc", "p-123", "C" + "1" * 30])
def test_produit_ref_invalide_422(env, ref):
    r = env.client.get(f"/v1/products/{ref}", headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"
    assert env.fake.catalog.product_calls == []


def test_favoris(env):
    body = env.client.get("/v1/favorites", headers=AUTH).json()
    assert body["stale"] is False
    assert body["shelves"][0]["name"] == "Crèmerie"
    assert body["shelves"][0]["products"][0]["product_id"] == "p1"


def test_fidelite_sans_numero_de_carte_en_clair(env):
    body = env.client.get("/v1/loyalty", headers=AUTH).json()
    assert body["balance_cents"] == 1234
    assert body["vouchers_savings_cents"] == 300
    assert body["challenges_balance_cents"] is None
    assert body["card_number_masked"] == "•••• 1234"
    assert "card_number" not in body


def test_creneau(env):
    body = env.client.get("/v1/slots/next", headers=AUTH).json()
    slot = {"text": "Dès demain 10h", "starts_at": "2026-11-27T10:00"}
    assert body == {"stale": False, "cached_at": None, "slot": slot}
    env.fake.account.slot = None
    env.horloge.t += 901
    assert env.client.get("/v1/slots/next", headers=AUTH).json() == {"stale": False, "cached_at": None, "slot": None}


# ---------- passerelle indisponible et erreurs ----------


def test_bloque_sert_le_cache_perime(env):
    env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    env.horloge.t += 601  # périmé
    env.fake.catalog.error = DataDomeChallenge(403, None)
    r = env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    assert r.status_code == 200
    assert r.json()["stale"] is True
    assert r.json()["products"][0]["product_id"] == "p1"
    assert env.gateway.state is GatewayState.BLOCKED


def test_bloque_sans_cache_503_retry_after(env):
    env.gateway.state = GatewayState.BLOCKED
    r = env.client.get("/v1/cart", headers=AUTH)
    assert r.status_code == 503
    assert r.json()["error"] == "blocked"
    assert r.headers["retry-after"] == "3600"
    assert env.fake.cart.get_calls == 0


def test_session_expiree_503_waiting_human(env):
    env.fake.session.authenticated = False
    r = env.client.get("/v1/favorites", headers=AUTH)
    assert r.status_code == 503
    assert r.json()["error"] == "waiting_human"
    assert r.headers["retry-after"] == "300"


def test_session_expiree_sert_le_cache_frais_sans_appel(env):
    env.client.get("/v1/cart", headers=AUTH)
    env.gateway.state = GatewayState.WAITING_HUMAN
    r = env.client.get("/v1/cart", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["stale"] is False  # encore frais : servi sans toucher à la passerelle


def test_reseau_503_retry_after_30(env):
    env.fake.catalog.error = NetworkError("délai dépassé")
    r = env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    assert r.status_code == 503
    assert r.json()["error"] == "network"
    assert r.headers["retry-after"] == "30"
    assert env.gateway.state is GatewayState.OK


def test_reseau_sert_le_cache_perime(env):
    env.client.get("/v1/products/C123", headers=AUTH)
    env.horloge.t += 3601
    env.fake.catalog.error = NetworkError("délai dépassé")
    r = env.client.get("/v1/products/C123", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["stale"] is True


@pytest.mark.parametrize(
    "exc",
    [SchemaChanged("fiche : champ disparu"), ApiError(500, "/recherche", '{"nom":"Jean Dupont"}')],
)
def test_amont_502_sans_corps_auchan(env, exc):
    env.fake.catalog.error = exc
    r = env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    assert r.status_code == 502
    assert r.json()["error"] == "upstream"
    assert "Dupont" not in r.text


def test_session_refusee_en_cours_de_lecture(env):
    env.fake.catalog.error = NotAuthenticated("expirée")
    r = env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    assert r.status_code == 503
    assert r.json()["error"] == "waiting_human"


def test_erreur_interne_500_sans_trace(tmp_path, env):
    env.fake.catalog.error = RuntimeError("secret: jean.dupont@example.org")
    client = TestClient(env.app, raise_server_exceptions=False)
    r = client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    assert r.status_code == 500
    assert r.json()["error"] == "internal"
    assert "dupont" not in r.text
    assert "Traceback" not in r.text


def test_route_inconnue_404_au_format_commun(env):
    r = env.client.get("/v1/inconnue", headers=AUTH)
    assert r.status_code == 404
    assert r.json()["error"] == "not_found"


def test_aucune_route_de_commande(env):
    # Routes de l'application (routeurs inclus dépliés) ET chemins publiés par le schéma OpenAPI.
    routes = flat_routes(env.app.routes)
    assert ("/v1/cart/sync", frozenset({"POST"})) in routes  # le dépliage voit bien les routes /v1
    chemins = [path for path, _ in routes] + list(env.client.get("/openapi.json").json()["paths"])
    for path in (p.lower() for p in chemins):
        for mot in ("checkout", "order", "commande", "payment", "paiement"):
            assert mot not in path, path
    for path, methods in routes:
        if path.startswith("/v1/slots"):
            assert methods <= {"GET", "HEAD"}, (path, methods)


# ---------- cache ----------


def test_ttl_cache():
    horloge = [0.0]
    cache = TTLCache(clock=lambda: horloge[0])
    assert cache.get("cart") is None
    cache.set("cart", {"a": 1}, ttl=60)
    assert cache.get("cart") == ({"a": 1}, True)
    horloge[0] = 61
    assert cache.get("cart") == ({"a": 1}, False)  # périmé mais gardé pour le mode dégradé
    cache.set("search:lait", 1, ttl=600)
    cache.set("search:pain", 2, ttl=600)
    cache.invalidate("search:")
    assert cache.get("search:lait") is None and cache.get("cart") is not None
    cache.invalidate()
    assert cache.get("cart") is None


def test_ttl_cache_borne():
    cache = TTLCache(max_entries=2)
    for i in range(3):
        cache.set(f"k{i}", i, ttl=10)
    assert cache.get("k0") is None
    assert cache.get("k2") == (2, True)


def test_cache_expose_sur_app_state(env):
    env.client.get("/v1/cart", headers=AUTH)
    env.app.state.cache.invalidate("cart")
    env.client.get("/v1/cart", headers=AUTH)
    assert env.fake.cart.get_calls == 2


# ---------- démarrage sans passerelle fournie ----------


def test_lifespan_construit_la_passerelle(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    app = create_app(ApiSettings(tokens=(JETON,), profile="test"))
    with TestClient(app) as client:
        assert client.get("/v1/health").json() == {"state": "ok", "last_success": None}
        assert app.state.gateway is not None
    assert (tmp_path / "test.db").exists()


def test_journal_de_reponse_inattendue_sans_corps(env, caplog):
    from auchan_drive.auchan.transport import Response, read_json

    try:
        read_json(Response(200, {}, "<html>MARQUEUR-PERSO</html>", "https://www.auchan.fr/recherche"), "/recherche")
    except SchemaChanged as levee:
        env.fake.catalog.error = levee
    with caplog.at_level(logging.DEBUG):
        r = env.client.get("/v1/products/search", params={"q": "lait"}, headers=AUTH)
    assert r.status_code == 502
    assert "MARQUEUR-PERSO" not in r.text
    assert "MARQUEUR-PERSO" not in caplog.text
    assert "SchemaChanged" in caplog.text and "/v1/products/search" in caplog.text


# ---------- passerelle occupée (longue synchro) : lecture courte, cache ou 503 busy ----------


@pytest.fixture
def verrou_tenu(env, monkeypatch):
    """Le verrou de la passerelle est pris (une synchro tourne) ; délai de lecture raccourci."""
    from auchan_drive.api import routers

    assert routers.READ_LOCK_TIMEOUT == 2.0
    monkeypatch.setattr(routers, "READ_LOCK_TIMEOUT", 0.05)
    assert env.gateway._lock.acquire()
    yield
    env.gateway._lock.release()


def test_occupee_sans_cache_503_busy(env, verrou_tenu):
    r = env.client.get("/v1/cart", headers=AUTH)
    assert r.status_code == 503
    assert r.json()["error"] == "busy"
    assert r.headers["retry-after"] == "5"
    assert env.fake.cart.get_calls == 0


def test_occupee_sert_le_cache_perime(env, monkeypatch):
    env.client.get("/v1/cart", headers=AUTH)
    env.horloge.t += 61  # périmé
    from auchan_drive.api import routers

    monkeypatch.setattr(routers, "READ_LOCK_TIMEOUT", 0.05)
    assert env.gateway._lock.acquire()
    try:
        r = env.client.get("/v1/cart", headers=AUTH)
    finally:
        env.gateway._lock.release()
    assert r.status_code == 200
    assert r.json()["stale"] is True
    assert env.fake.cart.get_calls == 1


def test_health_check_ne_bloque_pas_si_occupee(env, verrou_tenu):
    r = env.client.get("/v1/health?check=1")
    assert r.status_code == 200
    assert r.json()["state"] == "ok"
    assert env.fake.session.ensure_calls == 0  # pas de vérification : état courant

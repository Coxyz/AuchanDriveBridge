"""API : écritures du panier (tâches 202), tâches, correspondances, cache après écriture, documentation."""

from __future__ import annotations

import logging
import threading
from datetime import datetime

import pytest

from auchan_drive.api.cache import TTLCache
from auchan_drive.auchan.transport import Response, read_json
from auchan_drive.domain.errors import ApiError, SchemaChanged
from auchan_drive.worker import GatewayState
from tests.api.conftest import AUTH, flat_routes

CANDIDAT = {
    "product_ref": "C1001",
    "product_id": "p1",
    "offer_id": "o-p1",
    "name": "Lait",
    "unit_price_cents": 199,
}


def _put_item(env, product_id="p1", body=None, **headers):
    body = body if body is not None else {"offer_id": "o-p1", "quantity": 5}
    return env.client.put(f"/v1/cart/items/{product_id}", json=body, headers={**AUTH, **headers})


def _sync(env, items, **headers):
    return env.client.post("/v1/cart/sync", json={"items": items}, headers={**AUTH, **headers})


def _job(env, job_id):
    r = env.client.get(f"/v1/jobs/{job_id}", headers=AUTH)
    assert r.status_code == 200
    return r.json()


# ---------- PUT /cart/items ----------


def test_put_item_202_et_location(env):
    r = _put_item(env)
    assert r.status_code == 202
    body = r.json()
    assert set(body) == {"job_id", "status"}
    assert body["status"] == "queued"
    assert r.headers["location"] == f"/v1/jobs/{body['job_id']}"
    assert env.fake.cart.update_calls == []  # rien n'est écrit avant le worker

    env.gateway.run_once()
    job = _job(env, body["job_id"])
    assert job["status"] == "done"
    assert job["kind"] == "set_item"
    assert job["result"]["actual"] == 5
    assert job["error"] is None
    assert {"id", "kind", "status", "result", "error", "created_at", "updated_at", "attempts"} <= set(job)


def test_put_item_quantite_zero_retire(env):
    r = _put_item(env, body={"offer_id": "o-p1", "quantity": 0})
    assert r.status_code == 202
    env.gateway.run_once()
    assert env.fake.cart.lines == []


def test_quantite_13_sans_force_422(env):
    r = _put_item(env, body={"offer_id": "o-p1", "quantity": 13})
    assert r.status_code == 422
    assert r.json()["error"] == "limit_exceeded"
    assert env.gateway.run_once() is None  # aucune tâche créée


def test_quantite_13_avec_force_acceptee(env):
    r = _put_item(env, body={"offer_id": "o-p1", "quantity": 13, "force": True})
    assert r.status_code == 202


def test_quantite_99_avec_force_acceptee(env):
    assert _put_item(env, body={"offer_id": "o-p1", "quantity": 99, "force": True}).status_code == 202


@pytest.mark.parametrize("quantity", [100, 1_000_000])
def test_quantite_au_dela_de_99_refusee_meme_avec_force(env, quantity):
    r = _put_item(env, body={"offer_id": "o-p1", "quantity": quantity, "force": True})
    assert r.status_code == 422
    assert r.json()["error"] == "limit_exceeded"
    assert env.gateway.run_once() is None  # aucune tâche créée
    assert env.fake.cart.update_calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"offer_id": "o-p1"},
        {"quantity": 2},
        {"offer_id": "", "quantity": 2},
        {"offer_id": "o-p1", "quantity": -1},
        {"offer_id": "o-p1", "quantity": "3"},
        {"offer_id": "o-p1", "quantity": 2.5},
        {"offer_id": "o-p1", "quantity": 2, "offerId": "x"},
        {"offer_id": "o p1", "quantity": 2},
        {"offer_id": "../o-p1", "quantity": 2},
    ],
)
def test_put_item_corps_invalide_422(env, body):
    r = _put_item(env, body=body)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"


def test_put_item_bloque_503(env):
    env.gateway.state = GatewayState.BLOCKED
    r = _put_item(env)
    assert r.status_code == 503
    assert r.json()["error"] == "blocked"
    assert r.headers["retry-after"] == "3600"


def test_ecritures_sans_jeton_401(env):
    assert env.client.put("/v1/cart/items/p1", json={"offer_id": "o", "quantity": 1}).status_code == 401
    assert env.client.post("/v1/cart/sync", json={"items": [{"label": "lait"}]}).status_code == 401
    assert env.gateway.run_once() is None


# ---------- POST /cart/sync ----------


def test_sync_202(env):
    r = _sync(env, [{"label": "Lait", "quantity": 1}, {"label": "pain"}])
    assert r.status_code == 202
    assert r.headers["location"] == f"/v1/jobs/{r.json()['job_id']}"


def test_sync_liste_vide_422(env):
    r = _sync(env, [])
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"


@pytest.mark.parametrize(
    "items",
    [
        [{"label": ""}],
        [{"label": "   "}],
        [{"label": "x" * 81}],
        [{"label": "lait", "quantity": 0}],
        [{"label": "lait", "quantity": "2"}],
        [{"label": f"article {i}"} for i in range(101)],
    ],
)
def test_sync_corps_invalide_422(env, items):
    r = _sync(env, items)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"


def test_sync_100_articles_acceptes(env):
    assert _sync(env, [{"label": f"article {i}"} for i in range(100)]).status_code == 202


# ---------- Idempotency-Key ----------


def test_idempotency_meme_corps_meme_tache(env):
    r1 = _put_item(env, **{"Idempotency-Key": "cle-1"})
    r2 = _put_item(env, **{"Idempotency-Key": "cle-1"})
    assert r1.status_code == r2.status_code == 202
    assert r1.json()["job_id"] == r2.json()["job_id"]
    s1 = _sync(env, [{"label": "lait"}], **{"Idempotency-Key": "cle-2"})
    s2 = _sync(env, [{"label": "lait"}], **{"Idempotency-Key": "cle-2"})
    assert s1.json()["job_id"] == s2.json()["job_id"]
    assert s1.json()["job_id"] != r1.json()["job_id"]


def test_idempotency_rejouee_apres_execution_donne_l_etat_courant(env):
    r1 = _put_item(env, **{"Idempotency-Key": "cle-1"})
    env.gateway.run_once()
    r2 = _put_item(env, **{"Idempotency-Key": "cle-1"})
    assert r2.status_code == 202
    assert r2.json() == {"job_id": r1.json()["job_id"], "status": "done"}
    assert env.gateway.run_once() is None  # pas de seconde écriture


def test_idempotency_autre_corps_409(env):
    _put_item(env, **{"Idempotency-Key": "cle-1"})
    r = _put_item(env, body={"offer_id": "o-p1", "quantity": 6}, **{"Idempotency-Key": "cle-1"})
    assert r.status_code == 409
    assert r.json()["error"] == "idempotency_conflict"
    r = _put_item(env, product_id="p2", **{"Idempotency-Key": "cle-1"})  # autre produit = autre corps
    assert r.status_code == 409


def test_sans_idempotency_deux_taches(env):
    assert _put_item(env).json()["job_id"] != _put_item(env).json()["job_id"]


@pytest.mark.parametrize("key", ["", "x" * 101])
def test_idempotency_key_invalide_422(env, key):
    r = _put_item(env, **{"Idempotency-Key": key})
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"


# ---------- GET /jobs ----------


def test_job_inconnu_404(env):
    r = env.client.get("/v1/jobs/inconnu", headers=AUTH)
    assert r.status_code == 404
    assert r.json()["error"] == "not_found"


def test_job_sans_jeton_401(env):
    job_id = _put_item(env).json()["job_id"]
    assert env.client.get(f"/v1/jobs/{job_id}").status_code == 401


# ---------- /mappings ----------


def test_mapping_aller_retour_libelle_normalise(env):
    r = env.client.put("/v1/mappings/Lait%20", json={**CANDIDAT, "default_qty": 2}, headers=AUTH)
    assert r.status_code == 200
    stored = {"key": "lait", **CANDIDAT, "default_qty": 2, "stale": False}
    assert r.json() == stored
    assert env.client.get("/v1/mappings", headers=AUTH).json() == [stored]
    assert env.gateway.mappings.get("LAIT").product_id == "p1"


def test_mapping_accepte_un_candidat_tel_quel(env):
    body = {**CANDIDAT, "source": "favorite", "default_qty": 1}
    assert env.client.put("/v1/mappings/lait", json=body, headers=AUTH).status_code == 200


def test_mapping_remplace_et_liste_triee(env):
    for label in ("pain", "Écrémé", "beurre"):
        env.client.put(f"/v1/mappings/{label}", json={**CANDIDAT, "default_qty": 1}, headers=AUTH)
    env.client.put("/v1/mappings/PAIN", json={**CANDIDAT, "name": "Baguette", "default_qty": 3}, headers=AUTH)
    body = env.client.get("/v1/mappings", headers=AUTH).json()
    assert [m["key"] for m in body] == ["beurre", "ecreme", "pain"]
    assert body[2]["name"] == "Baguette" and body[2]["default_qty"] == 3


def test_mapping_put_ne_touche_pas_auchan(env):
    env.client.put("/v1/mappings/lait", json={**CANDIDAT, "default_qty": 1}, headers=AUTH)
    assert env.fake.session.ensure_calls == 0
    assert env.fake.cart.get_calls == 0


@pytest.mark.parametrize(
    "body",
    [
        {**CANDIDAT, "default_qty": 0},
        {**CANDIDAT, "default_qty": 13},
        {k: v for k, v in CANDIDAT.items() if k != "offer_id"} | {"default_qty": 1},
        {**CANDIDAT, "product_id": "", "default_qty": 1},
        {**CANDIDAT, "default_qty": 1, "inconnu": 1},
        {**CANDIDAT, "default_qty": 1, "source": "devine"},
        {**CANDIDAT, "default_qty": 1, "unit_price_cents": 0},
        {**CANDIDAT, "default_qty": 1, "product_id": "p 1"},
        {**CANDIDAT, "default_qty": 1, "offer_id": "o/p1"},
        {**CANDIDAT, "default_qty": 1, "product_ref": "Cabc"},
        {**CANDIDAT, "default_qty": 1, "product_ref": "C" + "1" * 21},
    ],
)
def test_mapping_corps_invalide_422(env, body):
    r = env.client.put("/v1/mappings/lait", json=body, headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"


def test_mapping_identifiants_au_format_reel(env):
    body = {
        "product_ref": "1815434",  # sans « C » : accepté aussi
        "product_id": "fe940762-4d98-46f6-b193-b7e7dd6ba000",
        "offer_id": "03de7d5c-e479-5b05-8e60-2f4035b2636a",
        "name": "Lait",
        "unit_price_cents": None,
        "default_qty": 1,
    }
    assert env.client.put("/v1/mappings/lait", json=body, headers=AUTH).status_code == 200


def test_mapping_libelle_avec_barre_oblique(env):
    url = "/v1/mappings/Lait%201%2F2%20%C3%A9cr%C3%A9m%C3%A9"
    r = env.client.put(url, json={**CANDIDAT, "default_qty": 1}, headers=AUTH)
    assert r.status_code == 200
    assert r.json()["key"] == "lait 1/2 ecreme"
    assert [m["key"] for m in env.client.get("/v1/mappings", headers=AUTH).json()] == ["lait 1/2 ecreme"]
    assert env.client.delete(url, headers=AUTH).status_code == 204
    assert env.client.get("/v1/mappings", headers=AUTH).json() == []


def test_mapping_libelle_vide_422(env):
    r = env.client.put("/v1/mappings/%20%20", json={**CANDIDAT, "default_qty": 1}, headers=AUTH)
    assert r.status_code == 422
    assert r.json()["error"] == "invalid"


def test_mapping_delete_204_puis_404(env):
    env.client.put("/v1/mappings/lait", json={**CANDIDAT, "default_qty": 1}, headers=AUTH)
    r = env.client.delete("/v1/mappings/LAIT", headers=AUTH)
    assert r.status_code == 204
    assert r.content == b""
    r = env.client.delete("/v1/mappings/lait", headers=AUTH)
    assert r.status_code == 404
    assert r.json()["error"] == "not_found"
    assert env.client.get("/v1/mappings", headers=AUTH).json() == []


def test_mappings_sans_jeton_401(env):
    assert env.client.get("/v1/mappings").status_code == 401
    assert env.client.put("/v1/mappings/lait", json={**CANDIDAT, "default_qty": 1}).status_code == 401
    assert env.client.delete("/v1/mappings/lait").status_code == 401


# ---------- bout en bout : choix puis resynchro ----------


def test_choix_puis_resynchro(env):
    r = _sync(env, [{"label": "Lait"}])
    env.gateway.run_once()
    job = _job(env, r.json()["job_id"])
    assert job["status"] == "needs_choice"
    (item,) = job["result"]["items"]
    assert item["status"] == "needs_choice"
    assert item["key"] == "lait"
    premier = item["candidates"][0]
    assert premier["product_id"] == "p1"
    assert env.fake.cart.update_calls == []

    r = env.client.put(f"/v1/mappings/{item['label']}", json={**premier, "default_qty": 3}, headers=AUTH)
    assert r.status_code == 200

    r = _sync(env, [{"label": "Lait"}])
    env.gateway.run_once()
    job = _job(env, r.json()["job_id"])
    assert job["status"] == "done"
    (item,) = job["result"]["items"]
    assert item["status"] == "updated"
    assert (item["product_id"], item["before"], item["after"]) == ("p1", 2, 3)
    assert env.client.get("/v1/cart", headers=AUTH).json()["lines"][0]["desired"] == 3


# ---------- cache et écritures asynchrones (R16) ----------


def test_cache_panier_rafraichi_apres_la_tache(env):
    assert env.client.get("/v1/cart", headers=AUTH).json()["lines"][0]["desired"] == 2
    _put_item(env, body={"offer_id": "o-p1", "quantity": 5})
    cached = env.client.get("/v1/cart", headers=AUTH).json()
    assert cached["lines"][0]["desired"] == 2  # tâche pas encore exécutée : ancien panier en cache
    assert cached["cached_at"] is not None
    env.gateway.run_once()
    fresh = env.client.get("/v1/cart", headers=AUTH).json()
    assert fresh["lines"][0]["desired"] == 5
    assert fresh["cached_at"] is None  # relu chez Auchan, pas servi par le cache


def test_cache_course_invalidation_pendant_la_lecture(env):
    """Une tâche finit (invalidation) entre la lecture d'Auchan et la mise en cache : rien n'est gardé."""
    get = env.fake.cart.get

    def get_puis_invalidation():
        cart = get()
        env.app.state.cache.invalidate("cart")
        return cart

    env.fake.cart.get = get_puis_invalidation
    assert env.client.get("/v1/cart", headers=AUTH).status_code == 200
    env.fake.cart.get = get
    env.client.get("/v1/cart", headers=AUTH)
    assert env.fake.cart.get_calls == 2  # la 1re valeur n'a pas été mise en cache


def test_ttl_cache_generation():
    cache = TTLCache(clock=lambda: 0.0)
    gen = cache.generation()
    cache.invalidate("cart")
    assert cache.generation() != gen
    assert cache.set("cart", 1, ttl=60, generation=gen) is False
    assert cache.get("cart") is None
    assert cache.set("cart", 1, ttl=60, generation=cache.generation()) is True
    assert cache.set("autre", 2, ttl=60) is True
    assert cache.get("cart") == (1, True)


def test_cached_at_iso_utc(env):
    assert env.client.get("/v1/loyalty", headers=AUTH).json()["cached_at"] is None
    body = env.client.get("/v1/loyalty", headers=AUTH).json()
    moment = datetime.fromisoformat(body["cached_at"])
    assert moment.utcoffset() is not None and moment.utcoffset().total_seconds() == 0


def test_cached_at_garde_sur_le_cache_perime(env):
    env.client.get("/v1/favorites", headers=AUTH)
    env.horloge.t += 3601
    env.gateway.state = GatewayState.WAITING_HUMAN
    body = env.client.get("/v1/favorites", headers=AUTH).json()
    assert body["stale"] is True
    assert body["cached_at"] is not None


@pytest.mark.parametrize(
    ("prepare", "statut"),
    [
        (lambda env: None, "done"),
        (lambda env: setattr(env.fake.cart, "update_error", RuntimeError("panne")), "failed"),
    ],
)
def test_on_job_done_appele_hors_verrou(env, prepare, statut):
    vus = []

    def rappel(job):
        env.gateway.read(lambda c: None)  # interblocage si le verrou était encore tenu
        vus.append(job.status.value)

    env.gateway.on_job_done = rappel
    prepare(env)
    _put_item(env)
    t = threading.Thread(target=env.gateway.run_once, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive()
    assert vus == [statut]


def test_on_job_done_needs_choice(env):
    vus = []
    env.gateway.on_job_done = lambda job: vus.append(job.status.value)
    _sync(env, [{"label": "inconnu"}])
    env.gateway.run_once()
    assert vus == ["needs_choice"]


def test_on_job_done_pas_appele_sans_tache_ni_si_rendue_a_la_file(env):
    from auchan_drive.domain.errors import NetworkError

    vus = []
    env.gateway.on_job_done = vus.append
    assert env.gateway.run_once() is None
    env.fake.cart.update_error = NetworkError("délai")
    _put_item(env)
    assert env.gateway.run_once().status.value == "queued"
    assert vus == []


def test_on_job_done_erreur_avalee_et_journalisee(env, caplog):
    def rappel(job):
        raise RuntimeError("rappel cassé")

    env.gateway.on_job_done = rappel
    job_id = _put_item(env).json()["job_id"]
    with caplog.at_level(logging.ERROR, logger="auchan_drive.worker"):
        job = env.gateway.run_once()
    assert job.status.value == "done"
    assert _job(env, job_id)["status"] == "done"
    assert any("rappel" in rec.getMessage() for rec in caplog.records)


# ---------- documentation (R15) et routes ----------


def test_documentation_sans_jeton_schema_seulement(env):
    r = env.client.get("/docs")
    assert r.status_code == 200
    assert "swagger" in r.text.lower()
    assert env.client.get("/redoc").status_code == 404
    schema = env.client.get("/openapi.json").json()
    schemes = schema["components"]["securitySchemes"]
    assert any((s["type"], s["scheme"]) == ("http", "bearer") for s in schemes.values())
    assert "security" in schema["paths"]["/v1/cart"]["get"]
    assert "security" in schema["paths"]["/v1/cart/sync"]["post"]
    assert "security" not in schema["paths"]["/v1/health"]["get"]
    assert env.fake.cart.get_calls == 0 and env.fake.session.ensure_calls == 0


ROUTES_V1 = {
    ("GET", "/v1/health"),
    ("GET", "/v1/products/search"),
    ("GET", "/v1/products/{ref}"),
    ("GET", "/v1/cart"),
    ("PUT", "/v1/cart/items/{product_id}"),
    ("POST", "/v1/cart/sync"),
    ("GET", "/v1/favorites"),
    ("GET", "/v1/loyalty"),
    ("GET", "/v1/slots/next"),
    ("GET", "/v1/jobs/{job_id}"),
    ("GET", "/v1/mappings"),
    ("PUT", "/v1/mappings/{label:path}"),
    ("DELETE", "/v1/mappings/{label:path}"),
}


def test_routes_v1_exactement_celles_prevues(env):
    vues = {
        (method, path)
        for path, methods in flat_routes(env.app.routes)
        if path.startswith("/v1")
        for method in methods - {"HEAD"}
    }
    assert vues == ROUTES_V1
    docs = {path for path, _ in flat_routes(env.app.routes) if not path.startswith("/v1")}
    assert docs == {"/docs", "/docs/oauth2-redirect", "/openapi.json"}


def test_seule_health_est_publique(env):
    for method, path in ROUTES_V1 - {("GET", "/v1/health")}:
        url = path.replace("{label:path}", "lait").format(ref="C123", product_id="p1", job_id="x")
        r = env.client.request(method, url, json={})
        assert r.status_code == 401, (method, path)


# ---------- aucune donnée d'Auchan dans les tâches ni les journaux ----------


def _non_json() -> SchemaChanged:
    try:
        read_json(Response(200, {}, "<html>MARQUEUR-PERSO</html>", "https://www.auchan.fr/cart/update"), "/cart/update")
    except SchemaChanged as exc:
        return exc
    raise AssertionError("SchemaChanged attendue")


@pytest.mark.parametrize(
    "erreur",
    [lambda: ApiError(500, "/cart/update", '{"client":"MARQUEUR-PERSO"}'), _non_json],
    ids=["api_error", "schema_changed"],
)
def test_tache_en_echec_sans_corps_d_auchan(env, caplog, erreur):
    env.fake.cart.update_error = erreur()
    job_id = _put_item(env).json()["job_id"]
    with caplog.at_level(logging.DEBUG):
        env.gateway.run_once()
    job = _job(env, job_id)
    assert job["status"] == "failed"
    assert job["error"]
    assert "MARQUEUR-PERSO" not in str(job)
    assert "MARQUEUR-PERSO" not in caplog.text

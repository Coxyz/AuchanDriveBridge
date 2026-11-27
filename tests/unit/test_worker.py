"""Passerelle unique vers Auchan : verrou, file de tâches, états de session. Faux client, base temporaire."""

from __future__ import annotations

import json
import threading
import time

import pytest

from auchan_drive.domain.errors import (
    ApiError,
    DataDomeChallenge,
    Interrupted,
    LimitExceeded,
    NetworkError,
    NotAuthenticated,
    SchemaChanged,
)
from auchan_drive.domain.models import FavoriteShelf
from auchan_drive.domain.sync import Mapping
from auchan_drive.storage.db import Database
from auchan_drive.storage.jobs import JobRepo, JobStatus
from auchan_drive.storage.mappings import MappingRepo
from auchan_drive.storage.state import StateRepo
from auchan_drive.worker import MAX_CANDIDATE_SEARCHES, AuchanGateway, GatewayBusy, GatewayState, GatewayUnavailable
from tests.fakes import CAPTCHA_URL, FakeAuchanClient, FakeCartApi, FakeCatalogApi, fake_product

MAX = 30000


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "gw.db")
    yield database
    database.close()


class Usine:
    """`client_factory` qui compte ses appels et rend toujours le même faux client."""

    def __init__(self, client: FakeAuchanClient | None = None):
        self.client = client or FakeAuchanClient()
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.client


def gateway(db, client: FakeAuchanClient | None = None, **kw) -> tuple[AuchanGateway, Usine]:
    usine = Usine(client)
    kw.setdefault("poll_interval", 0.05)
    return AuchanGateway(usine, db, max_cart_cents=MAX, **kw), usine


def mapping(label: str, pid: str, qty: int = 1, price: int | None = 100) -> Mapping:
    return Mapping(label, f"C{pid}", pid, f"o-{pid}", f"Produit {pid}", default_qty=qty, unit_price_cents=price)


def quantites(cart: FakeCartApi) -> dict[str, int]:
    return {ln.product_id: ln.desired for ln in cart.lines}


def datadome() -> DataDomeChallenge:
    return DataDomeChallenge(403, CAPTCHA_URL)


# --- lectures --------------------------------------------------------------------------------------


def test_read_rend_la_valeur_et_note_le_succes(db):
    gw, usine = gateway(db)
    assert gw.state is GatewayState.OK and gw.last_success is None
    assert gw.read(lambda c: c.cart.get().cart_id) == "fake-cart"
    assert gw.last_success is not None
    assert usine.client.session.ensure_calls == 1  # session vérifiée au premier usage
    assert usine.client.transport.saves == 1  # cookies renouvelés persistés
    gw.read(lambda c: c.cart.get())
    assert usine.client.session.ensure_calls == 1  # pas à chaque lecture
    assert usine.calls == 1  # un seul client pour toute la vie de la passerelle


def test_datadome_bloque_et_persiste(db):
    gw, _ = gateway(db)

    def bloque(client):
        raise datadome()

    with pytest.raises(GatewayUnavailable) as exc:
        gw.read(bloque)
    assert exc.value.state is GatewayState.BLOCKED
    assert gw.state is GatewayState.BLOCKED
    valeur = json.loads(StateRepo(db).get("blocked"))
    assert valeur["reason"] == "datadome_http_403" and valeur["since"]
    assert CAPTCHA_URL not in StateRepo(db).get("blocked")

    neuve, usine = gateway(db)
    assert neuve.state is GatewayState.BLOCKED
    appels = []
    with pytest.raises(GatewayUnavailable):
        neuve.read(lambda c: appels.append(1))
    assert appels == [] and usine.calls == 0  # aucun client créé, aucune requête
    assert neuve.run_once() is None
    assert neuve.check_session() is GatewayState.BLOCKED
    with pytest.raises(GatewayUnavailable):
        neuve.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)


def test_read_session_expiree_waiting_human(db):
    gw, usine = gateway(db)
    usine.client.session.authenticated = False
    with pytest.raises(GatewayUnavailable) as exc:
        gw.read(lambda c: c.cart.get())
    assert exc.value.state is GatewayState.WAITING_HUMAN
    assert gw.state is GatewayState.WAITING_HUMAN
    # Tant que le fichier de cookies n'a pas bougé : plus aucune requête.
    usine.client.session.authenticated = True
    with pytest.raises(GatewayUnavailable):
        gw.read(lambda c: c.cart.get())
    assert usine.client.session.ensure_calls == 1
    assert usine.client.cart.get_calls == 0


def test_read_not_authenticated_dans_la_lecture(db):
    gw, _ = gateway(db)

    def expire(client):
        raise NotAuthenticated("HTTP 401")

    with pytest.raises(GatewayUnavailable):
        gw.read(expire)
    assert gw.state is GatewayState.WAITING_HUMAN


def test_jamais_deux_appels_simultanes(db):
    gw, _ = gateway(db)
    en_cours, maxi = [0], [0]
    garde = threading.Lock()

    def lent(client):
        with garde:
            en_cours[0] += 1
            maxi[0] = max(maxi[0], en_cours[0])
        time.sleep(0.01)
        with garde:
            en_cours[0] -= 1
        return True

    def boucle():
        for _ in range(15):
            gw.read(lent)

    threads = [threading.Thread(target=boucle) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert maxi[0] == 1


def test_worker_et_lectures_ne_se_chevauchent_pas(db):
    """Le worker prend le même verrou que les lectures."""
    en_cours, maxi = [0], [0]

    class CartEspion(FakeCartApi):
        def get(self):
            en_cours[0] += 1
            maxi[0] = max(maxi[0], en_cours[0])
            time.sleep(0.005)
            try:
                return super().get()
            finally:
                en_cours[0] -= 1

    client = FakeAuchanClient(CartEspion())
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    gw.start()
    try:
        jobs = [gw.submit("sync", {"items": [{"label": "lait", "quantity": n}]}, None) for n in (1, 2, 3)]
        for _ in range(20):
            gw.read(lambda c: c.cart.get())
        _attend(db, [j.id for j in jobs])
    finally:
        gw.stop(timeout=2)
    assert maxi[0] == 1
    assert quantites(client.cart) == {"p1": 3}


def test_lectures_en_rafale_n_affament_pas_le_worker(db):
    gw, usine = gateway(db)
    MappingRepo(db).put(mapping("lait", "p1"))
    arret = threading.Event()

    def rafale():
        while not arret.is_set():
            gw.read(lambda c: time.sleep(0.002))

    lecteurs = [threading.Thread(target=rafale) for _ in range(3)]
    for t in lecteurs:
        t.start()
    gw.start()
    try:
        job = gw.submit("sync", {"items": [{"label": "lait", "quantity": 2}]}, None)
        _attend(db, [job.id], delai=5)
    finally:
        arret.set()
        for t in lecteurs:
            t.join()
        gw.stop(timeout=2)
    assert quantites(usine.client.cart) == {"p1": 2}


# --- tâches ----------------------------------------------------------------------------------------


def _attend(db, ids, delai=3.0):
    repo = JobRepo(db)
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        if all(repo.get(i).status not in (JobStatus.QUEUED, JobStatus.RUNNING) for i in ids):
            return
        time.sleep(0.01)
    raise AssertionError("tâches non terminées : " + ", ".join(repo.get(i).status for i in ids))


def test_submit_kind_inconnu(db):
    gw, _ = gateway(db)
    with pytest.raises(ValueError):
        gw.submit("checkout", {}, None)


def test_submit_set_item_plafond(db):
    gw, _ = gateway(db)
    with pytest.raises(LimitExceeded):
        gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 13, "force": False}, None)


def test_submit_idempotent(db):
    gw, _ = gateway(db)
    payload = {"items": [{"label": "lait", "quantity": None}]}
    a = gw.submit("sync", payload, "cle")
    b = gw.submit("sync", payload, "cle")
    assert a.id == b.id


def test_set_item(db):
    gw, usine = gateway(db)
    job = gw.submit("set_item", {"product_id": "p1", "offer_id": "o-p1", "quantity": 2, "force": False}, None)
    assert job.status is JobStatus.QUEUED
    fini = gw.run_once()
    assert fini.id == job.id and fini.status is JobStatus.DONE
    assert quantites(usine.client.cart) == {"p1": 2}
    assert fini.result == {
        "product_id": "p1",
        "requested": 2,
        "actual": 2,
        "ok": True,
        "cart_total_cents": 200,
    }
    assert usine.client.session.ensure_calls == 1  # session vérifiée avant la tâche
    assert usine.client.transport.saves == 1
    assert gw.last_success is not None
    assert gw.run_once() is None  # file vide


def test_deux_synchros_successives_ne_doublent_rien(db):
    gw, usine = gateway(db)
    repo = MappingRepo(db)
    repo.put(mapping("lait", "p1", qty=2))
    repo.put(mapping("pain", "p2", qty=1))
    payload = {"items": [{"label": "Lait", "quantity": None}, {"label": "pain", "quantity": 3}]}
    a = gw.submit("sync", payload, None)
    b = gw.submit("sync", payload, None)
    assert a.id != b.id

    premier = gw.run_once()
    second = gw.run_once()

    assert (premier.id, second.id) == (a.id, b.id)  # dans l'ordre d'arrivée
    assert quantites(usine.client.cart) == {"p1": 2, "p2": 3}
    assert [i["status"] for i in premier.result["items"]] == ["updated", "updated"]
    assert [i["status"] for i in second.result["items"]] == ["unchanged", "unchanged"]
    assert premier.status is second.status is JobStatus.DONE
    item = premier.result["items"][0]
    assert item == {
        "label": "Lait",
        "key": "lait",
        "status": "updated",
        "product_id": "p1",
        "name": "Produit p1",
        "before": 0,
        "after": 2,
        "reason": None,
        "candidates": [],
    }
    assert premier.result["cart_total_cents"] == 500


def test_tache_interrompue_rejouee_sans_doublon(db):
    client = FakeAuchanClient()
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1", qty=2))
    job = gw.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)
    gw.run_once()  # le panier est écrit…
    JobRepo(db).set_status(job.id, JobStatus.RUNNING)  # …mais le processus meurt avant la fin
    ecritures = len(client.cart.update_calls)

    neuve, _ = gateway(db, client)
    neuve.start()
    try:
        _attend(db, [job.id])
    finally:
        neuve.stop(timeout=2)
    rejouee = JobRepo(db).get(job.id)
    assert rejouee.status is JobStatus.DONE
    assert quantites(client.cart) == {"p1": 2}
    assert len(client.cart.update_calls) == ecritures  # aucune écriture de plus
    assert rejouee.result["items"][0]["status"] == "unchanged"


def test_recover_remet_en_file_et_purge(db):
    gw, _ = gateway(db)
    job = gw.submit("sync", {"items": [{"label": "x", "quantity": None}]}, None)
    JobRepo(db).set_status(job.id, JobStatus.RUNNING)
    gw.recover()
    assert JobRepo(db).get(job.id).status is JobStatus.QUEUED


def test_needs_choice_avec_candidats(db):
    favoris = [FavoriteShelf("Crèmerie", "n1", [fake_product("f1", "Lait demi-écrémé bio")])]
    catalog = FakeCatalogApi(
        results=[fake_product("s1", "Lait entier"), fake_product("s2", "Pain de mie")],
        favorites=favoris,
    )
    client = FakeAuchanClient(catalog=catalog)
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("beurre", "p9"))
    job = gw.submit(
        "sync",
        {
            "items": [
                {"label": "Lait ", "quantity": None},
                {"label": "pain", "quantity": 2},
                {"label": "beurre", "quantity": None},
            ]
        },
        None,
    )
    fini = gw.run_once()
    assert fini.id == job.id
    assert fini.status is JobStatus.NEEDS_CHOICE
    lait, pain, beurre = fini.result["items"]
    assert lait["label"] == "Lait " and lait["key"] == "lait"
    assert lait["status"] == "needs_choice" and lait["product_id"] is None
    assert lait["candidates"][0]["product_id"] == "f1" and lait["candidates"][0]["source"] == "favorite"
    assert set(lait["candidates"][0]) == {"product_ref", "product_id", "offer_id", "name", "unit_price_cents", "source"}
    assert pain["status"] == "needs_choice" and pain["candidates"]
    assert beurre["status"] == "updated" and beurre["candidates"] == []
    assert catalog.favorites_calls == 1  # favoris lus une seule fois


def test_indisponible_marque_stale_et_needs_choice(db):
    cart = FakeCartApi(fail_products={"p1": "99001"})
    catalog = FakeCatalogApi(results=[fake_product("p1", "Lait A"), fake_product("s2", "Lait B")])
    client = FakeAuchanClient(cart, catalog=catalog)
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    gw.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)
    fini = gw.run_once()
    assert fini.status is JobStatus.NEEDS_CHOICE
    item = fini.result["items"][0]
    assert item["status"] == "unavailable" and item["reason"] == "99001"
    assert [c["product_id"] for c in item["candidates"]] == ["s2"]  # pas le produit refusé
    assert MappingRepo(db).get("lait").stale is True


def test_panne_serveur_ne_marque_pas_stale(db):
    cart = FakeCartApi(fail_products={"p1": None})  # HTTP 503 sans code Auchan
    client = FakeAuchanClient(cart)
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    gw.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)
    fini = gw.run_once()
    assert fini.result["items"][0]["reason"] == "http_503"
    assert MappingRepo(db).get("lait").stale is False
    assert client.catalog.search_calls == []


def test_session_expiree_garde_la_tache(db):
    client = FakeAuchanClient()
    client.session.authenticated = False
    gw, _ = gateway(db, client)
    job = gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 1, "force": False}, None)

    rendu = gw.run_once()
    assert rendu.id == job.id and rendu.status is JobStatus.QUEUED
    assert gw.state is GatewayState.WAITING_HUMAN
    assert client.cart.update_calls == []

    # Fichier de cookies inchangé : la tâche attend, sans aucune requête.
    assert gw.run_once() is None
    assert gw.check_session() is GatewayState.WAITING_HUMAN
    assert client.session.ensure_calls == 1
    assert JobRepo(db).get(job.id).status is JobStatus.QUEUED

    # Un humain relance `import-chrome` : le fichier change, la session repart.
    client.session.authenticated = True
    client.transport.changed = True
    fini = gw.run_once()
    assert fini.id == job.id and fini.status is JobStatus.DONE
    assert gw.state is GatewayState.OK
    assert quantites(client.cart) == {"p1": 1}


def test_session_expiree_pendant_l_ecriture(db):
    """Un 401 sur /cart/update en pleine synchro : la tâche attend, rien n'est marqué indisponible."""
    client = FakeAuchanClient()
    client.cart.expire_on_update = True
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    MappingRepo(db).put(mapping("pain", "p2"))
    job = gw.submit("sync", {"items": [{"label": "lait", "quantity": None}, {"label": "pain", "quantity": None}]}, None)
    rendu = gw.run_once()
    assert rendu.status is JobStatus.QUEUED and rendu.result is None
    assert gw.state is GatewayState.WAITING_HUMAN
    assert MappingRepo(db).get("lait").stale is False
    assert MappingRepo(db).get("pain").stale is False

    client.transport.changed = True
    fini = gw.run_once()
    assert fini.id == job.id and fini.status is JobStatus.DONE
    assert quantites(client.cart) == {"p1": 1, "p2": 1}


def test_check_session_sort_de_waiting_human_si_le_fichier_change(db):
    client = FakeAuchanClient()
    gw, _ = gateway(db, client)
    client.session.authenticated = False
    assert gw.check_session() is GatewayState.WAITING_HUMAN
    client.session.authenticated = True
    assert gw.check_session() is GatewayState.WAITING_HUMAN  # fichier inchangé : pas de requête
    assert client.session.ensure_calls == 1
    client.transport.changed = True
    assert gw.check_session() is GatewayState.OK
    assert client.session.ensure_calls == 2
    assert gw.read(lambda c: "ok") == "ok"


def test_check_session_en_ok_verifie_la_session(db):
    client = FakeAuchanClient()
    gw, _ = gateway(db, client)
    assert gw.check_session() is GatewayState.OK
    assert gw.check_session() is GatewayState.OK
    assert client.session.ensure_calls == 2  # /health?check=1 interroge toujours Auchan


def test_rechargement_des_cookies_reverifie_la_session(db):
    client = FakeAuchanClient()
    gw, _ = gateway(db, client)
    gw.read(lambda c: None)
    client.transport.changed = True  # `refresh` lancé depuis la CLI
    gw.read(lambda c: None)
    assert client.transport.reloads == 1
    assert client.session.ensure_calls == 2


def test_datadome_pendant_une_tache(db):
    client = FakeAuchanClient()
    client.session.error = datadome()
    gw, _ = gateway(db, client)
    a = gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 1, "force": False}, None)
    b = gw.submit("set_item", {"product_id": "p2", "offer_id": "o", "quantity": 1, "force": False}, None)
    rendu = gw.run_once()
    assert rendu.id == a.id and rendu.status is JobStatus.BLOCKED
    assert CAPTCHA_URL not in (rendu.error or "")
    assert gw.state is GatewayState.BLOCKED
    assert StateRepo(db).get("blocked") is not None
    assert gw.run_once() is None
    assert JobRepo(db).get(b.id).status is JobStatus.QUEUED
    assert client.session.ensure_calls == 1


def test_autre_erreur_auchan_echoue(db):
    client = FakeAuchanClient(store=None)  # pas de drive : AuchanError
    gw, _ = gateway(db, client)
    gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 1, "force": False}, None)
    fini = gw.run_once()
    assert fini.status is JobStatus.FAILED and "drive" in fini.error
    assert gw.state is GatewayState.OK


def test_une_exception_inattendue_ne_tue_pas_le_worker(db):
    gw, usine = gateway(db)
    MappingRepo(db).put(mapping("lait", "p1"))
    casse = gw.submit("sync", {"pas_d_items": True}, None)  # KeyError dans l'exécution
    bonne = gw.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)
    gw.start()
    try:
        _attend(db, [casse.id, bonne.id])
        assert gw._thread.is_alive()
    finally:
        gw.stop(timeout=2)
    assert JobRepo(db).get(casse.id).status is JobStatus.FAILED
    assert JobRepo(db).get(bonne.id).status is JobStatus.DONE


def test_start_idempotent_et_stop(db):
    gw, _ = gateway(db)
    gw.start()
    thread = gw._thread
    gw.start()
    assert gw._thread is thread and thread.daemon
    gw.stop(timeout=2)
    assert not thread.is_alive()


def test_submit_reveille_le_worker(db):
    gw, _ = gateway(db, poll_interval=60)  # sans réveil, la tâche attendrait une minute
    gw.start()
    try:
        time.sleep(0.05)  # le worker est en attente
        job = gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 1, "force": False}, None)
        _attend(db, [job.id], delai=2)
    finally:
        gw.stop(timeout=2)


def test_last_success_persiste(db):
    gw, _ = gateway(db)
    gw.read(lambda c: None)
    neuve, _ = gateway(db)
    assert neuve.last_success == gw.last_success


# --- correctifs de relecture ----------------------------------------------------------------------


def test_403_sans_code_session_valide_unavailable_sans_stale(db):
    client = FakeAuchanClient()
    client.cart.update_error = ApiError(403, "/cart/update", "Forbidden")
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    gw.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)
    fini = gw.run_once()
    assert fini.status is JobStatus.DONE
    assert fini.result["items"][0]["status"] == "unavailable"
    assert fini.result["items"][0]["reason"] == "http_403"
    assert gw.state is GatewayState.OK
    assert MappingRepo(db).get("lait").stale is False


def test_session_refusee_a_repetition_ne_boucle_pas(db):
    """Chaque `import-chrome` relance la tâche ; si l'écriture reste refusée, elle finit `failed`."""
    client = FakeAuchanClient()
    client.cart.expire_forever = True
    gw, _ = gateway(db, client)
    job = gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 1, "force": False}, None)
    statuts = []
    for _ in range(6):
        rendu = gw.run_once()
        if rendu is not None:
            statuts.append(rendu.status)
        client.transport.changed = True  # un humain réimporte ses cookies
    assert statuts == [JobStatus.QUEUED, JobStatus.QUEUED, JobStatus.FAILED]
    fini = JobRepo(db).get(job.id)
    assert fini.error == "session refusée à répétition"
    assert fini.attempts == 3


def test_waiting_human_autre_erreur_d_ensure_sans_nouvelle_requete(db):
    client = FakeAuchanClient()
    client.session.authenticated = False
    gw, _ = gateway(db, client)
    assert gw.check_session() is GatewayState.WAITING_HUMAN
    client.session.error = ApiError(503, "/auth/user-info", "Service Unavailable")
    client.transport.changed = True
    avant = client.session.ensure_calls
    assert gw.run_once() is None
    assert gw.run_once() is None
    assert client.session.ensure_calls - avant == 1
    assert gw.state is GatewayState.WAITING_HUMAN
    assert gw.check_session() is GatewayState.WAITING_HUMAN  # fichier inchangé : aucune requête
    assert client.session.ensure_calls - avant == 1


def test_waiting_human_autre_erreur_d_ensure_avec_taches(db):
    client = FakeAuchanClient()
    client.session.authenticated = False
    gw, _ = gateway(db, client)
    for n in (1, 2):
        gw.submit("set_item", {"product_id": f"p{n}", "offer_id": "o", "quantity": 1, "force": False}, None)
    gw.run_once()  # → waiting_human
    client.session.error = ApiError(503, "/auth/user-info", "Service Unavailable")
    client.transport.changed = True
    avant = client.session.ensure_calls
    for _ in range(3):
        gw.run_once()
    assert client.session.ensure_calls - avant == 1
    assert gw.state is GatewayState.WAITING_HUMAN


def test_erreur_reseau_tache_rejouee_puis_failed(db):
    client = FakeAuchanClient()
    client.cart.update_error = NetworkError("POST /cart/update : réseau indisponible (ConnectError)")
    gw, _ = gateway(db, client)
    job = gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 1, "force": False}, None)
    statuts = [gw.run_once().status for _ in range(3)]
    assert statuts == [JobStatus.QUEUED, JobStatus.QUEUED, JobStatus.FAILED]
    assert JobRepo(db).get(job.id).error == "réseau indisponible"
    assert gw.state is GatewayState.OK
    assert gw.run_once() is None


def test_erreur_reseau_passagere_puis_succes(db):
    client = FakeAuchanClient()
    client.cart.update_error = NetworkError("coupure")
    gw, _ = gateway(db, client)
    gw.submit("set_item", {"product_id": "p1", "offer_id": "o", "quantity": 1, "force": False}, None)
    assert gw.run_once().status is JobStatus.QUEUED
    client.cart.update_error = None
    assert gw.run_once().status is JobStatus.DONE
    assert quantites(client.cart) == {"p1": 1}


def test_read_laisse_remonter_l_erreur_reseau(db):
    gw, _ = gateway(db)

    def coupe(client):
        raise NetworkError("coupure")

    with pytest.raises(NetworkError):
        gw.read(coupe)
    assert gw.state is GatewayState.OK


# --- arrêt du service --------------------------------------------------------------------------------


def test_arret_en_pleine_synchro_laisse_la_tache_en_file(db):
    """`shutdown` : le transport refuse tout nouvel envoi, la tâche repart en file sans consommer
    d'essai, et la fermeture (httpx, SQLite) n'a lieu qu'une fois le thread terminé."""
    entree = threading.Event()

    class CartArrete(FakeCartApi):
        def update(self, cart, items, seller_id):
            entree.set()
            # Ce que fait le vrai `Transport.request` quand l'arrêt est demandé avant l'envoi.
            assert client.transport.interrupted.wait(5)
            raise Interrupted("arrêt du service")

    client = FakeAuchanClient(CartArrete())
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    gw.start()
    job = gw.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)
    assert entree.wait(5)
    fermetures = []
    gw.shutdown(lambda: fermetures.append(gw._thread.is_alive()), timeout=5)

    assert fermetures == [False]  # fermé après la fin du thread
    rendu = JobRepo(db).get(job.id)
    assert rendu.status is JobStatus.QUEUED
    assert rendu.attempts == 0 and rendu.error is None
    assert client.cart.update_calls == []


def test_arret_dont_le_join_expire_ferme_sous_le_verrou(db):
    """Thread encore là après le délai : la fermeture attend que le worker rende le verrou."""
    entree, relache = threading.Event(), threading.Event()
    ordre: list[str] = []

    class CartLent(FakeCartApi):
        def update(self, cart, items, seller_id):
            entree.set()
            assert relache.wait(5)
            ordre.append("écriture finie")
            raise Interrupted("arrêt du service")

    client = FakeAuchanClient(CartLent())
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    gw.start()
    gw.submit("sync", {"items": [{"label": "lait", "quantity": None}]}, None)
    assert entree.wait(5)
    arret = threading.Thread(target=gw.shutdown, args=(lambda: ordre.append("fermeture"),), kwargs={"timeout": 0.01})
    arret.start()
    relache.set()
    arret.join(5)
    assert ordre == ["écriture finie", "fermeture"]


# --- synchro longue : recherches de candidats bornées, verrou court pour les lectures ----------------


def test_recherches_de_candidats_bornees_par_synchro(db):
    assert MAX_CANDIDATE_SEARCHES == 10
    client = FakeAuchanClient(catalog=FakeCatalogApi(results=[fake_product("s1", "Produit trouvé")]))
    gw, _ = gateway(db, client)
    labels = [f"article {n:02d}" for n in range(12)]
    gw.submit("sync", {"items": [{"label": lb, "quantity": None} for lb in labels]}, None)
    fini = gw.run_once()
    assert fini.status is JobStatus.NEEDS_CHOICE
    assert len(client.catalog.search_calls) == 10
    items = fini.result["items"]
    assert all(i["status"] == "needs_choice" for i in items)
    assert all(i["candidates"] for i in items[:10])
    assert [(i["candidates"], i["reason"]) for i in items[10:]] == [([], "candidats_non_cherches")] * 2


@pytest.mark.parametrize(
    "erreur", [ApiError(500, "/recherche", "boom"), SchemaChanged("recherche : page inattendue")]
)
def test_recherche_de_candidats_en_echec_ne_fait_pas_echouer_la_synchro(db, erreur):
    class CatalogEnPanne(FakeCatalogApi):
        def search(self, text):
            super().search(text)
            raise erreur

    client = FakeAuchanClient(catalog=CatalogEnPanne())
    gw, _ = gateway(db, client)
    MappingRepo(db).put(mapping("lait", "p1"))
    gw.submit("sync", {"items": [{"label": "lait", "quantity": None}, {"label": "pain", "quantity": 2}]}, None)
    fini = gw.run_once()
    assert fini.status is JobStatus.NEEDS_CHOICE  # pas `failed` : le panier est déjà écrit
    lait, pain = fini.result["items"]
    assert lait["status"] == "updated"
    assert pain["status"] == "needs_choice" and pain["candidates"] == []
    assert quantites(client.cart) == {"p1": 1}


def test_datadome_pendant_la_recherche_de_candidats_bloque_toujours(db):
    class CatalogBloque(FakeCatalogApi):
        def search(self, text):
            raise datadome()

    client = FakeAuchanClient(catalog=CatalogBloque())
    gw, _ = gateway(db, client)
    gw.submit("sync", {"items": [{"label": "pain", "quantity": 2}]}, None)
    fini = gw.run_once()
    assert fini.status is JobStatus.BLOCKED
    assert gw.state is GatewayState.BLOCKED


def _tient_le_verrou(gw):
    """Un thread prend le verrou de la passerelle (comme une longue synchro) jusqu'à `relache`."""
    pris, relache = threading.Event(), threading.Event()

    def tenir():
        with gw._lock:
            pris.set()
            relache.wait(5)

    th = threading.Thread(target=tenir)
    th.start()
    assert pris.wait(5)
    return relache, th


def test_lecture_avec_delai_verrou_occupe_gateway_busy(db):
    gw, _ = gateway(db)
    relache, th = _tient_le_verrou(gw)
    appels = []
    try:
        with pytest.raises(GatewayBusy):
            gw.read(lambda c: appels.append(1), lock_timeout=0.05)
        assert gw.check_session(lock_timeout=0.05) is GatewayState.OK  # état courant, sans requête
    finally:
        relache.set()
        th.join(5)
    assert appels == []
    # Les tickets abandonnés ne bloquent personne ensuite.
    assert gw.read(lambda c: "ok", lock_timeout=0.05) == "ok"
    assert gw.read(lambda c: "encore") == "encore"
    assert gw.run_once() is None

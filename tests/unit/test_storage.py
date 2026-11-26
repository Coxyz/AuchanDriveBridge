"""Stockage SQLite : correspondances, tâches (idempotence, purge) et état de la passerelle."""

from __future__ import annotations

import os
import stat
import threading
from datetime import UTC, datetime, timedelta

import pytest

from auchan_drive.config import Profile
from auchan_drive.domain.errors import AuchanError, IdempotencyConflict
from auchan_drive.domain.sync import Mapping
from auchan_drive.storage import db as db_module
from auchan_drive.storage.db import SCHEMA_VERSION, Database
from auchan_drive.storage.jobs import JobRepo, JobStatus
from auchan_drive.storage.mappings import MappingRepo
from auchan_drive.storage.state import StateRepo


@pytest.fixture
def db(tmp_path):
    database = Database(tmp_path / "state" / "test.db")
    yield database
    database.close()


class Horloge:
    """Horloge injectable, avancée à la main (pas de sleep)."""

    def __init__(self):
        self.t = datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)

    def __call__(self):
        return self.t

    def avance(self, **kw):
        self.t += timedelta(**kw)


# --- Database -----------------------------------------------------------------------------------


def test_profile_db_file(tmp_path):
    assert Profile("dev", tmp_path).db_file == tmp_path / "dev.db"


def test_fichier_en_0600_et_dossier_prive(tmp_path):
    chemin = tmp_path / "sous" / "p.db"
    database = Database(chemin)
    try:
        MappingRepo(database).put(Mapping("a", None, "p", "o", "A"))  # force l'écriture WAL
        assert stat.S_IMODE(os.stat(chemin).st_mode) == 0o600
        assert stat.S_IMODE(os.stat(chemin.parent).st_mode) == 0o700
        for suffixe in ("-wal", "-shm"):
            annexe = chemin.with_name(chemin.name + suffixe)
            assert annexe.exists()
            assert stat.S_IMODE(os.stat(annexe).st_mode) & 0o077 == 0
    finally:
        database.close()


def test_fichier_existant_trop_ouvert_est_resserre(tmp_path):
    chemin = tmp_path / "p.db"
    chemin.touch()
    os.chmod(chemin, 0o644)
    Database(chemin).close()
    assert stat.S_IMODE(os.stat(chemin).st_mode) == 0o600


def test_wal_et_version(db):
    with db.transaction() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 1


def test_reouverture_sans_remigration(tmp_path, monkeypatch):
    chemin = tmp_path / "p.db"
    d1 = Database(chemin)
    MappingRepo(d1).put(Mapping("Lait", "C1", "p1", "o1", "Lait demi-écrémé"))
    d1.close()

    appels = []
    monkeypatch.setattr(db_module, "MIGRATIONS", [lambda conn: appels.append(1)])
    d2 = Database(chemin)
    try:
        assert appels == []
        assert MappingRepo(d2).get("lait") is not None
    finally:
        d2.close()


def test_transaction_rollback_si_exception(db):
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO gateway_state(key, value, updated_at) VALUES ('k', 'v', 't')")
            raise RuntimeError("boum")
    assert StateRepo(db).get("k") is None


def test_acces_depuis_plusieurs_threads(db):
    repo = StateRepo(db)
    erreurs = []

    def ecrit(i):
        try:
            for j in range(20):
                repo.set(f"k{i}", str(j))
        except Exception as e:  # pragma: no cover
            erreurs.append(e)

    threads = [threading.Thread(target=ecrit, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert erreurs == []
    assert repo.get("k3") == "19"


# --- MappingRepo --------------------------------------------------------------------------------


def test_mapping_aller_retour_libelle_normalise(db):
    repo = MappingRepo(db)
    m = Mapping("  Crème  FRAÎCHE ", "C42", "p42", "o42", "Crème épaisse", 2, 189, stale=False)
    repo.put(m)
    lu = repo.get("creme fraiche")
    assert lu == Mapping("creme fraiche", "C42", "p42", "o42", "Crème épaisse", 2, 189, False)
    assert repo.get("CRÈME fraîche") == lu  # lecture aussi normalisée


def test_mapping_put_remplace_et_all(db):
    repo = MappingRepo(db)
    repo.put(Mapping("lait", None, "p1", "o1", "Lait"))
    repo.put(Mapping("Lait", "C1", "p2", "o2", "Lait bio", 3))
    repo.put(Mapping("pain", None, "p3", "o3", "Pain"))
    tout = repo.all()
    assert set(tout) == {"lait", "pain"}
    assert tout["lait"].product_id == "p2" and tout["lait"].default_qty == 3
    assert tout["lait"].unit_price_cents is None and tout["pain"].product_ref is None


def test_mapping_delete_et_stale(db):
    repo = MappingRepo(db)
    repo.put(Mapping("lait", None, "p1", "o1", "Lait"))
    repo.mark_stale("LAIT")
    assert repo.get("lait").stale is True
    assert repo.delete("Lait") is True
    assert repo.delete("lait") is False
    assert repo.get("lait") is None
    repo.mark_stale("inconnu")  # sans effet, sans erreur


def test_put_conserve_le_stale_fourni(db):
    repo = MappingRepo(db)
    repo.put(Mapping("lait", None, "p1", "o1", "Lait", stale=True))
    assert repo.get("lait").stale is True
    repo.put(Mapping("lait", None, "p9", "o9", "Autre"))
    assert repo.get("lait").stale is False


# --- JobRepo ------------------------------------------------------------------------------------


def test_job_create_et_get(db):
    repo = JobRepo(db)
    job, cree = repo.create("cart_sync", {"items": [{"label": "é"}]})
    assert cree is True and len(job.id) == 32
    assert job.status is JobStatus.QUEUED and job.result is None and job.error is None
    assert repo.get(job.id) == job
    assert repo.get("absent") is None


def test_idempotence_meme_cle_meme_corps(db):
    repo = JobRepo(db)
    a, cree_a = repo.create("cart_sync", {"x": 1, "y": 2}, idempotency_key="K")
    b, cree_b = repo.create("cart_sync", {"y": 2, "x": 1}, idempotency_key="K")
    assert (cree_a, cree_b) == (True, False)
    assert a.id == b.id


def test_idempotence_meme_cle_autre_corps(db):
    repo = JobRepo(db)
    repo.create("cart_sync", {"x": 1}, idempotency_key="K")
    with pytest.raises(IdempotencyConflict):
        repo.create("cart_sync", {"x": 2}, idempotency_key="K")
    with pytest.raises(IdempotencyConflict):
        repo.create("cart_set", {"x": 1}, idempotency_key="K")  # autre kind = autre empreinte
    assert issubclass(IdempotencyConflict, AuchanError)


def test_sans_cle_deux_taches(db):
    repo = JobRepo(db)
    a, _ = repo.create("k", {})
    b, cree = repo.create("k", {})
    assert cree is True and a.id != b.id


def test_next_queued_la_plus_ancienne_et_set_status(db):
    h = Horloge()
    repo = JobRepo(db, now=h)
    a, _ = repo.create("k", {"n": 1})
    h.avance(seconds=5)
    b, _ = repo.create("k", {"n": 2})
    assert repo.next_queued().id == a.id
    repo.set_status(a.id, JobStatus.RUNNING)
    assert repo.next_queued().id == b.id
    h.avance(seconds=5)
    repo.set_status(a.id, JobStatus.DONE, result={"ok": "é"})
    fini = repo.get(a.id)
    assert fini.status is JobStatus.DONE and fini.result == {"ok": "é"}
    assert fini.updated_at > fini.created_at
    repo.set_status(b.id, JobStatus.FAILED, error="boum")
    assert repo.get(b.id).error == "boum"
    assert repo.next_queued() is None


def test_set_status_inconnu(db):
    with pytest.raises(KeyError):
        JobRepo(db).set_status("absent", JobStatus.DONE)


def test_requeue_running(db):
    repo = JobRepo(db)
    a, _ = repo.create("k", {"n": 1})
    b, _ = repo.create("k", {"n": 2})
    c, _ = repo.create("k", {"n": 3})
    repo.set_status(a.id, JobStatus.RUNNING)
    repo.set_status(b.id, JobStatus.RUNNING)
    repo.set_status(c.id, JobStatus.DONE)
    assert repo.requeue_running() == 2
    assert repo.get(a.id).status is JobStatus.QUEUED
    assert repo.get(c.id).status is JobStatus.DONE
    assert repo.requeue_running() == 0


def test_purge_seulement_les_taches_terminees_de_plus_de_7_jours(db):
    h = Horloge()
    repo = JobRepo(db, now=h)
    ids = {}
    for statut in JobStatus:
        job, _ = repo.create("k", {"s": statut.value}, idempotency_key=f"cle-{statut.value}")
        repo.set_status(job.id, statut)
        ids[statut] = job.id
    h.avance(days=8)
    recent, _ = repo.create("k", {"s": "recent"}, idempotency_key="cle-recent")
    repo.set_status(recent.id, JobStatus.DONE)

    assert repo.purge() == 3  # done, needs_choice, failed
    for statut in (JobStatus.DONE, JobStatus.NEEDS_CHOICE, JobStatus.FAILED):
        assert repo.get(ids[statut]) is None
    for statut in (JobStatus.QUEUED, JobStatus.RUNNING, JobStatus.WAITING_HUMAN, JobStatus.BLOCKED):
        assert repo.get(ids[statut]) is not None
    assert repo.get(recent.id) is not None
    # clé d'une tâche purgée : libre ; clé récente : toujours active
    _, cree = repo.create("k", {"s": "done"}, idempotency_key="cle-done")
    assert cree is True
    _, cree = repo.create("k", {"s": "recent"}, idempotency_key="cle-recent")
    assert cree is False


def test_purge_supprime_les_vieilles_cles(db):
    h = Horloge()
    repo = JobRepo(db, now=h)
    vieille, _ = repo.create("k", {"n": 1}, idempotency_key="vieille")  # reste queued
    h.avance(days=8)
    assert repo.purge() == 0
    nouvelle, cree = repo.create("k", {"n": 1}, idempotency_key="vieille")
    assert cree is True and nouvelle.id != vieille.id


def test_purge_seuil_personnalise(db):
    h = Horloge()
    repo = JobRepo(db, now=h)
    job, _ = repo.create("k", {})
    repo.set_status(job.id, JobStatus.DONE)
    h.avance(days=2)
    assert repo.purge(older_than_days=7) == 0
    assert repo.purge(older_than_days=1) == 1


# --- StateRepo ----------------------------------------------------------------------------------


def test_state_get_set_et_effacement(db):
    repo = StateRepo(db)
    assert repo.get("blocked") is None
    repo.set("blocked", "1")
    assert repo.get("blocked") == "1"
    repo.set("blocked", "2")
    assert repo.get("blocked") == "2"
    repo.set("blocked", None)
    assert repo.get("blocked") is None

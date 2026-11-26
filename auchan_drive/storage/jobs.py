"""Tâches asynchrones et clés d'idempotence."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from ..domain.errors import IdempotencyConflict
from .db import Database, iso, utc_now


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    NEEDS_CHOICE = "needs_choice"
    WAITING_HUMAN = "waiting_human"
    BLOCKED = "blocked"
    FAILED = "failed"


# Terminales = finies pour de bon : seules celles-là sont purgées. `queued`, `running`,
# `waiting_human` et `blocked` attendent encore (worker ou humain) et sont gardées quel que soit leur âge.
TERMINAL_STATUSES = (JobStatus.DONE, JobStatus.NEEDS_CHOICE, JobStatus.FAILED)


@dataclass(frozen=True)
class Job:
    id: str
    kind: str
    status: JobStatus
    payload: dict
    result: dict | None
    error: str | None
    created_at: str
    updated_at: str
    attempts: int = 0  # reprises après une erreur passagère (session refusée, réseau)


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _from_row(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        kind=row["kind"],
        status=JobStatus(row["status"]),
        payload=json.loads(row["payload"]),
        result=json.loads(row["result"]) if row["result"] is not None else None,
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        attempts=row["attempts"],
    )


class JobRepo:
    """`now` : horloge injectable (tests de purge sans sleep)."""

    def __init__(self, db: Database, now: Callable[[], datetime] = utc_now):
        self._db = db
        self._now = now

    def _stamp(self) -> str:
        return iso(self._now())

    def create(self, kind: str, payload: dict, idempotency_key: str | None = None) -> tuple[Job, bool]:
        """Crée une tâche `queued`. Renvoie `(tâche, créée)`.

        Même clé et même empreinte (SHA-256 du JSON canonique de `{kind, payload}`) : la tâche
        existante et `False`. Même clé, autre empreinte : `IdempotencyConflict`.
        """
        payload_json = _dumps(payload)
        digest = hashlib.sha256(_dumps({"kind": kind, "payload": payload}).encode()).hexdigest()
        with self._db.transaction() as conn:
            if idempotency_key is not None:
                known = conn.execute(
                    "SELECT request_hash, job_id FROM idempotency WHERE key = ?", (idempotency_key,)
                ).fetchone()
                if known:
                    if known["request_hash"] != digest:
                        raise IdempotencyConflict(
                            f"La clé d'idempotence {idempotency_key!r} a déjà servi pour une autre requête."
                        )
                    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (known["job_id"],)).fetchone()
                    return _from_row(row), False
            now = self._stamp()
            job_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO jobs (id, kind, status, payload, result, error, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, NULL, NULL, ?, ?)",
                (job_id, kind, JobStatus.QUEUED.value, payload_json, now, now),
            )
            if idempotency_key is not None:
                conn.execute(
                    "INSERT INTO idempotency (key, request_hash, job_id, created_at) VALUES (?, ?, ?, ?)",
                    (idempotency_key, digest, job_id, now),
                )
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _from_row(row), True

    def get(self, job_id: str) -> Job | None:
        with self._db.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _from_row(row) if row else None

    def next_queued(self) -> Job | None:
        """La plus ancienne tâche `queued` (à égalité de date, l'ordre d'insertion)."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = ? ORDER BY created_at, rowid LIMIT 1", (JobStatus.QUEUED.value,)
            ).fetchone()
        return _from_row(row) if row else None

    def set_status(
        self, job_id: str, status: JobStatus, *, result: dict | None = None, error: str | None = None
    ) -> None:
        """Change l'état (et écrit `result` / `error` tels quels). `KeyError` si la tâche n'existe pas."""
        with self._db.transaction() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = ?, result = ?, error = ?, updated_at = ? WHERE id = ?",
                (
                    JobStatus(status).value,
                    _dumps(result) if result is not None else None,
                    error,
                    self._stamp(),
                    job_id,
                ),
            )
        if cur.rowcount == 0:
            raise KeyError(job_id)

    def bump_attempts(self, job_id: str) -> int:
        """Ajoute une reprise à la tâche et renvoie le nouveau total. `KeyError` si elle n'existe pas."""
        with self._db.transaction() as conn:
            row = conn.execute(
                "UPDATE jobs SET attempts = attempts + 1 WHERE id = ? RETURNING attempts", (job_id,)
            ).fetchone()
        if row is None:
            raise KeyError(job_id)
        return row["attempts"]

    def fail_blocked(self, error: str) -> int:
        """Passe toutes les tâches `blocked` en `failed` (avec `error`), pour qu'elles deviennent purgeables."""
        with self._db.transaction() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = ?, error = ?, updated_at = ? WHERE status = ?",
                (JobStatus.FAILED.value, error, self._stamp(), JobStatus.BLOCKED.value),
            )
        return cur.rowcount

    def requeue_running(self) -> int:
        """Au démarrage : les tâches restées `running` (processus interrompu) repassent `queued`."""
        with self._db.transaction() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE status = ?",
                (JobStatus.QUEUED.value, self._stamp(), JobStatus.RUNNING.value),
            )
        return cur.rowcount

    def purge(self, older_than_days: int = 7) -> int:
        """Supprime les tâches terminales (done, needs_choice, failed) plus vieilles que le seuil.

        Supprime aussi les clés d'idempotence de ces tâches, et les clés orphelines (sans tâche) plus
        vieilles que le seuil. La clé d'une tâche encore en cours (queued, running, waiting_human,
        blocked) est gardée quel que soit son âge : rejouer la requête ne doit pas créer de doublon.
        Renvoie le nombre de tâches supprimées.
        """
        cutoff = iso(self._now() - timedelta(days=older_than_days))
        marks = ",".join("?" for _ in TERMINAL_STATUSES)
        terminal = [s.value for s in TERMINAL_STATUSES]
        with self._db.transaction() as conn:
            conn.execute(
                f"DELETE FROM idempotency WHERE job_id IN "
                f"(SELECT id FROM jobs WHERE status IN ({marks}) AND updated_at < ?) "
                f"OR (created_at < ? AND job_id NOT IN (SELECT id FROM jobs))",
                (*terminal, cutoff, cutoff),
            )
            cur = conn.execute(f"DELETE FROM jobs WHERE status IN ({marks}) AND updated_at < ?", (*terminal, cutoff))
        return cur.rowcount

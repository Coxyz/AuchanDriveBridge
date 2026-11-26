"""Connexion SQLite partagée entre threads, schéma versionné par `PRAGMA user_version`."""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from ..config import ensure_private_dir


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    """Date ISO 8601 UTC à la seconde (triable comme du texte)."""
    return moment.astimezone(UTC).isoformat(timespec="seconds")


def _migration_1(conn: sqlite3.Connection) -> None:
    # Pas d'`executescript` : il valide la transaction en cours (la migration doit rester atomique).
    for statement in _SCHEMA_1.split(";"):
        if statement.strip():
            conn.execute(statement)


_SCHEMA_1 = """
        CREATE TABLE mappings (
            label TEXT PRIMARY KEY,
            product_ref TEXT,
            product_id TEXT NOT NULL,
            offer_id TEXT NOT NULL,
            name TEXT NOT NULL,
            default_qty INTEGER NOT NULL DEFAULT 1,
            unit_price_cents INTEGER,
            stale INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            payload TEXT NOT NULL,
            result TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX jobs_status_created ON jobs (status, created_at);
        CREATE TABLE idempotency (
            key TEXT PRIMARY KEY,
            request_hash TEXT NOT NULL,
            job_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE gateway_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """


def _migration_2(conn: sqlite3.Connection) -> None:
    # Nombre de reprises d'une tâche après une erreur passagère (session refusée, réseau).
    conn.execute("ALTER TABLE jobs ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")


# Une migration = une fonction ; MIGRATIONS[i] fait passer de la version i à i + 1.
MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [_migration_1, _migration_2]
SCHEMA_VERSION = 2


class DatabaseTooNew(RuntimeError):
    """La base a été créée par une version plus récente du programme : on refuse d'y toucher."""


class Database:
    """Une connexion unique, partagée entre threads, sérialisée par un verrou.

    Toute opération des dépôts passe par `transaction()` : verrou pris, `BEGIN IMMEDIATE`, puis
    commit (ou rollback si exception). Le verrou n'est pas réentrant : pas de `transaction()` imbriquée.

    Droits : le fichier est créé en 0600 AVANT l'ouverture par SQLite (sans toucher à `umask`, qui
    est global au processus), le dossier parent est mis en 0700, et les fichiers annexes `-wal` /
    `-shm` sont resserrés en 0600 après l'activation du WAL (SQLite les crée avec le mode du fichier
    principal ; le chmod est une ceinture de sécurité).
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        ensure_private_dir(self.path.parent)
        os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
        os.chmod(self.path, 0o600)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        try:
            # busy_timeout d'abord : le passage en WAL prend lui-même un verrou sur la base.
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._migrate()
        except BaseException:
            self._conn.close()
            raise
        self._secure_side_files()

    def _migrate(self) -> None:
        with self.transaction() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise DatabaseTooNew(
                    f"{self.path} : schéma en version {version}, plus récente que celle de ce programme "
                    f"({SCHEMA_VERSION}). Mets à jour AuchanDriveBridge plutôt que d'utiliser cette base."
                )
            for numero in range(version, SCHEMA_VERSION):
                MIGRATIONS[numero](conn)
                conn.execute(f"PRAGMA user_version = {numero + 1}")

    def _secure_side_files(self) -> None:
        for suffixe in ("-wal", "-shm"):
            annexe = self.path.with_name(self.path.name + suffixe)
            if annexe.exists():
                os.chmod(annexe, 0o600)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            try:
                self._conn.execute("COMMIT")
            except BaseException:
                # COMMIT raté (disque plein, base occupée…) : on annule pour laisser la connexion
                # utilisable, sinon le prochain BEGIN échouerait (« transaction within a transaction »).
                if self._conn.in_transaction:
                    try:
                        self._conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise

    def close(self) -> None:
        with self._lock:
            self._conn.close()

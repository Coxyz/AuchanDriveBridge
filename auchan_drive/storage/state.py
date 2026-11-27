"""État clé/valeur de la passerelle (`blocked`, dernière requête réussie…)."""

from __future__ import annotations

import json
from pathlib import Path

from .db import Database, iso, utc_now

# Clé du blocage DataDome persistant (valeur JSON `{"since", "reason"}`), posée par la passerelle.
BLOCKED_KEY = "blocked"


class StateRepo:
    def __init__(self, db: Database):
        self._db = db

    def get(self, key: str) -> str | None:
        with self._db.transaction() as conn:
            row = conn.execute("SELECT value FROM gateway_state WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set(self, key: str, value: str | None) -> None:
        """Enregistre la valeur ; `None` efface la clé."""
        with self._db.transaction() as conn:
            if value is None:
                conn.execute("DELETE FROM gateway_state WHERE key = ?", (key,))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO gateway_state (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, value, iso(utc_now())),
                )


def read_blocked(db_file: Path) -> dict | None:
    """Blocage DataDome enregistré dans la base d'un profil (`{"since", "reason"}`), sinon None.

    Pour la CLI, qui n'a pas de base à elle : une base absente n'est PAS créée (aucun blocage).
    """
    if not Path(db_file).exists():
        return None
    db = Database(db_file)
    try:
        raw = StateRepo(db).get(BLOCKED_KEY)
    finally:
        db.close()
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {}

"""État clé/valeur de la passerelle (`blocked`, dernière requête réussie…)."""

from __future__ import annotations

from .db import Database, iso, utc_now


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

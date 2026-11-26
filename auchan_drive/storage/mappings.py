"""Table locale libellé → produit."""

from __future__ import annotations

import sqlite3
from dataclasses import replace

from ..domain.sync import Mapping, normalize_label
from .db import Database, iso, utc_now


def _from_row(row: sqlite3.Row) -> Mapping:
    return Mapping(
        label=row["label"],
        product_ref=row["product_ref"],
        product_id=row["product_id"],
        offer_id=row["offer_id"],
        name=row["name"],
        default_qty=row["default_qty"],
        unit_price_cents=row["unit_price_cents"],
        stale=bool(row["stale"]),
    )


class MappingRepo:
    """Les clés sont des libellés normalisés (`normalize_label`), à l'entrée comme à la lecture.

    Le `Mapping.label` renvoyé est donc la clé NORMALISÉE, pas le libellé saisi.
    """

    def __init__(self, db: Database):
        self._db = db

    def get(self, label: str) -> Mapping | None:
        with self._db.transaction() as conn:
            row = conn.execute("SELECT * FROM mappings WHERE label = ?", (normalize_label(label),)).fetchone()
        return _from_row(row) if row else None

    def all(self) -> dict[str, Mapping]:
        with self._db.transaction() as conn:
            rows = conn.execute("SELECT * FROM mappings ORDER BY label").fetchall()
        return {row["label"]: _from_row(row) for row in rows}

    def put(self, m: Mapping) -> None:
        """Insère ou remplace (le champ `stale` de `m` est enregistré tel quel)."""
        m = replace(m, label=normalize_label(m.label))
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO mappings (label, product_ref, product_id, offer_id, name, default_qty, "
                "unit_price_cents, stale, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    m.label,
                    m.product_ref,
                    m.product_id,
                    m.offer_id,
                    m.name,
                    m.default_qty,
                    m.unit_price_cents,
                    int(m.stale),
                    iso(utc_now()),
                ),
            )

    def delete(self, label: str) -> bool:
        with self._db.transaction() as conn:
            cur = conn.execute("DELETE FROM mappings WHERE label = ?", (normalize_label(label),))
        return cur.rowcount > 0

    def mark_stale(self, label: str) -> None:
        """Marque la correspondance périmée (produit refusé par Auchan) ; sans effet si elle n'existe pas."""
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE mappings SET stale = 1, updated_at = ? WHERE label = ?",
                (iso(utc_now()), normalize_label(label)),
            )

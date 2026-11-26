"""Lecture stricte des réponses JSON."""

from __future__ import annotations

from typing import Any

from ...domain.errors import SchemaChanged


def req(d: Any, *path: str) -> Any:
    """Lit d[path[0]][path[1]]… ou lève SchemaChanged avec le chemin manquant."""
    cur = d
    for i, key in enumerate(path):
        if not isinstance(cur, dict) or key not in cur or cur[key] is None:
            raise SchemaChanged(f"champ manquant : {'.'.join(path[: i + 1])}")
        cur = cur[key]
    return cur

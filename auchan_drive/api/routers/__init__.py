"""Routes de l'API et lecture commune « cache d'abord, passerelle ensuite »."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import Request

from ...domain.errors import NetworkError
from ...storage.db import iso, utc_now
from ...worker import AuchanGateway, GatewayBusy, GatewayUnavailable
from ..schemas import Fresh

# Attente maximale du verrou de la passerelle pour une lecture (une synchro peut le tenir longtemps).
READ_LOCK_TIMEOUT = 2.0

if TYPE_CHECKING:
    from ...auchan.client import AuchanClient


def get_gateway(request: Request) -> AuchanGateway:
    return request.app.state.gateway


def cached_read[F: Fresh](
    request: Request,
    key: str,
    ttl: float,
    fetch: Callable[[AuchanClient], Any],
    convert: Callable[[Any], F],
) -> F:
    """Sert le cache s'il est frais ; sinon lit Auchan via la passerelle et met en cache.

    Passerelle indisponible (`waiting_human`, `blocked`), occupée plus de `READ_LOCK_TIMEOUT` secondes
    par une tâche (`busy`) ou réseau en panne : une entrée périmée est servie avec `stale: true` ; sans
    entrée, l'erreur remonte (503 + `Retry-After`).

    Une réponse servie par le cache porte `cached_at` (date de la lecture chez Auchan) ; une réponse
    lue à l'instant a `cached_at: null`. La génération du cache est notée avant la lecture : si une
    tâche d'écriture se termine pendant ce temps, la valeur n'est pas mise en cache (voir `TTLCache`).
    """
    cache = request.app.state.cache
    hit = cache.get(key)
    if hit is not None and hit[1]:
        return hit[0]
    generation = cache.generation()
    try:
        value = get_gateway(request).read(fetch, lock_timeout=READ_LOCK_TIMEOUT)
    except (GatewayUnavailable, GatewayBusy, NetworkError):
        if hit is not None:
            return hit[0].model_copy(update={"stale": True})
        raise
    out = convert(value)
    cache.set(key, out.model_copy(update={"cached_at": iso(utc_now())}), ttl, generation=generation)
    return out

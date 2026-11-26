"""Routes de l'API et lecture commune « cache d'abord, passerelle ensuite »."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import Request

from ...domain.errors import NetworkError
from ...worker import AuchanGateway, GatewayUnavailable
from ..schemas import Fresh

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

    Passerelle indisponible (`waiting_human`, `blocked`) ou réseau en panne : une entrée périmée est
    servie avec `stale: true` ; sans entrée, l'erreur remonte (503 + `Retry-After`).
    """
    cache = request.app.state.cache
    hit = cache.get(key)
    if hit is not None and hit[1]:
        return hit[0]
    try:
        value = get_gateway(request).read(fetch)
    except (GatewayUnavailable, NetworkError):
        if hit is not None:
            return hit[0].model_copy(update={"stale": True})
        raise
    out = convert(value)
    cache.set(key, out, ttl)
    return out

"""Erreurs de l'API : toujours un corps `{"error": code, "detail": texte}`.

Les textes renvoyés sont fixes ou écrits par nous : jamais le corps d'une réponse d'Auchan, jamais
une trace (ils peuvent contenir des données personnelles).
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..domain.errors import (
    ApiError,
    AuchanError,
    IdempotencyConflict,
    LimitExceeded,
    NetworkError,
    NotFound,
    SchemaChanged,
)
from ..worker import GatewayBusy, GatewayState, GatewayUnavailable
from .server import route_template

log = logging.getLogger("auchan_drive.api")

RETRY_AFTER = {
    GatewayState.WAITING_HUMAN: 300,
    GatewayState.BLOCKED: 3600,
}
RETRY_AFTER_NETWORK = 30
RETRY_AFTER_BUSY = 5

_HTTP_CODES = {
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "idempotency_conflict",
    422: "invalid",
}


def error_response(status: int, code: str, detail: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail}, status_code=status, headers=headers)


def _validation_detail(exc: RequestValidationError) -> str:
    # Emplacement et message seulement : jamais la valeur reçue.
    parts = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err.get("loc", ()) if x not in ("query", "path", "body"))
        parts.append(f"{loc or 'requête'} : {err.get('msg', 'invalide')}")
    return " ; ".join(parts) or "requête invalide"


async def _gateway_unavailable(request: Request, exc: GatewayUnavailable) -> JSONResponse:
    return error_response(503, exc.state.value, str(exc), {"Retry-After": str(RETRY_AFTER.get(exc.state, 300))})


async def _busy(request: Request, exc: GatewayBusy) -> JSONResponse:
    return error_response(503, "busy", str(exc), {"Retry-After": str(RETRY_AFTER_BUSY)})


async def _network(request: Request, exc: NetworkError) -> JSONResponse:
    return error_response(
        503, "network", "Auchan injoignable pour le moment, réessaie plus tard",
        {"Retry-After": str(RETRY_AFTER_NETWORK)},
    )


async def _not_found(request: Request, exc: NotFound) -> JSONResponse:
    return error_response(404, "not_found", "introuvable chez Auchan")


async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
    log.warning("Auchan a répondu HTTP %s sur %s", exc.status, exc.path)
    return error_response(502, "upstream", f"Auchan a répondu HTTP {exc.status}")


async def _schema_changed(request: Request, exc: SchemaChanged) -> JSONResponse:
    # Type et gabarit de route seulement : le message peut citer un chemin d'Auchan, jamais un corps.
    log.warning("réponse d'Auchan inattendue (%s) sur %s %s", type(exc).__name__, request.method,
                route_template(request.scope))
    return error_response(502, "upstream", "réponse d'Auchan inattendue (le site a peut-être changé)")


async def _limit(request: Request, exc: LimitExceeded) -> JSONResponse:
    return error_response(422, "limit_exceeded", str(exc))


async def _idempotency(request: Request, exc: IdempotencyConflict) -> JSONResponse:
    return error_response(409, "idempotency_conflict", "Idempotency-Key déjà utilisée avec une autre requête")


async def _auchan(request: Request, exc: AuchanError) -> JSONResponse:
    log.warning("erreur Auchan : %s", type(exc).__name__)
    return error_response(502, "upstream", "erreur côté Auchan")


async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
    return error_response(422, "invalid", _validation_detail(exc))


async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _HTTP_CODES.get(exc.status_code, "error")
    detail = exc.detail if isinstance(exc.detail, str) else code
    return error_response(exc.status_code, code, detail, getattr(exc, "headers", None))


async def _internal(request: Request, exc: Exception) -> JSONResponse:
    # Gabarit de route, jamais le chemin brut (libellés, références).
    log.error("erreur interne (%s) sur %s %s", type(exc).__name__, request.method, route_template(request.scope))
    return error_response(500, "internal", "erreur interne")


def install_error_handlers(app: FastAPI) -> None:
    # Starlette choisit le gestionnaire de la classe la plus proche dans le MRO : `GatewayUnavailable`,
    # `NetworkError`, etc. passent avant le gestionnaire générique d'`AuchanError`.
    app.add_exception_handler(GatewayUnavailable, _gateway_unavailable)
    app.add_exception_handler(GatewayBusy, _busy)
    app.add_exception_handler(NetworkError, _network)
    app.add_exception_handler(NotFound, _not_found)
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(SchemaChanged, _schema_changed)
    app.add_exception_handler(LimitExceeded, _limit)
    app.add_exception_handler(IdempotencyConflict, _idempotency)
    app.add_exception_handler(AuchanError, _auchan)
    app.add_exception_handler(RequestValidationError, _validation)
    app.add_exception_handler(StarletteHTTPException, _http)
    app.add_exception_handler(Exception, _internal)

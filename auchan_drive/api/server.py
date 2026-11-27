"""Mise en service de l'application par uvicorn : enveloppe ASGI et configuration des journaux.

Deux protections contre les données personnelles dans les journaux :

- `SafeASGI` enveloppe l'application FastAPI. Starlette relance toujours l'exception d'une erreur 500
  après avoir envoyé la réponse de notre gestionnaire (`api/errors.py::_internal`) ; uvicorn
  l'écrirait alors avec sa trace, message de l'exception compris. L'enveloppe l'avale : le
  gestionnaire 500 a le dernier mot. Elle tient aussi le journal d'accès (`auchan_drive.access`) :
  méthode, gabarit de route (`/v1/mappings/{label}`, jamais le chemin brut, qui contient libellés et
  références), statut ; jamais la chaîne de requête (termes de recherche) ni l'adresse du client.
- `LOG_CONFIG` : journal d'accès d'uvicorn coupé, `auchan_drive` au niveau INFO, et sur chaque
  sortie un filtre `NoTraceback` qui remplace toute trace par le seul nom du type d'exception.
"""

from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger("auchan_drive.api")
access_log = logging.getLogger("auchan_drive.access")

_ERREUR_INTERNE = json.dumps({"error": "internal", "detail": "erreur interne"}).encode()
UNKNOWN_ROUTE = "<inconnue>"


def route_template(scope, static_paths: frozenset[str] = frozenset()) -> str:
    """Gabarit de la route servie (`/v1/mappings/{label}`), à journaliser à la place du chemin brut.

    FastAPI 0.165 range le gabarit complet, préfixe d'inclusion compris, dans
    `scope["fastapi"]["effective_route_context"].path_format` ; `scope["route"].path_format` n'a pas le
    préfixe `/v1` pour une route d'un routeur inclus. Pages fixes sans paramètre (`/docs`,
    `/openapi.json`) : leur chemin, s'il figure dans `static_paths`. Sinon `<inconnue>`.
    """
    context = (scope.get("fastapi") or {}).get("effective_route_context")
    template = getattr(context, "path_format", None)
    if isinstance(template, str):
        return template
    route = scope.get("route")
    template = getattr(route, "path_format", None)
    if isinstance(template, str):  # route déclarée directement sur l'application
        return template
    path = scope.get("path")
    return path if path in static_paths else UNKNOWN_ROUTE


class SafeASGI:
    """Enveloppe ASGI la plus extérieure : aucune exception ne remonte jusqu'au serveur."""

    def __init__(self, app: Any):
        self.app = app
        # Chemins fixes déclarés au niveau de l'application (`/docs`, `/openapi.json`…), sans paramètre.
        self.static_paths = frozenset(
            path for r in getattr(app, "routes", ()) if isinstance(path := getattr(r, "path", None), str)
            and "{" not in path
        )

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        status: int | None = None

        async def _send(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        method = scope.get("method", "?")
        try:
            await self.app(scope, receive, _send)
        except Exception as exc:  # c'est précisément le rôle de l'enveloppe
            if status is None:
                # Le gestionnaire 500 n'a pas pu répondre : réponse fixe, journalisée ici.
                log.error(
                    "erreur interne (%s) sur %s %s",
                    type(exc).__name__, method, route_template(scope, self.static_paths),
                )
                status = 500
                await send({
                    "type": "http.response.start",
                    "status": 500,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(_ERREUR_INTERNE)).encode())],
                })
                await send({"type": "http.response.body", "body": _ERREUR_INTERNE})
            # Sinon : déjà journalisée (type et chemin seulement) par le gestionnaire 500.
        access_log.info("%s %s %s", method, route_template(scope, self.static_paths), status)


class NoTraceback(logging.Filter):
    """Retire toute trace d'un enregistrement ; seul le nom du type d'exception est gardé."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info:
            exc_type = record.exc_info[0]
            name = exc_type.__name__ if exc_type is not None else "Exception"
            record.msg = f"{record.getMessage()} ({name})"
            record.args = ()
            record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        return True


LOG_CONFIG: dict[str, Any] = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"no_traceback": {"()": NoTraceback}},
    "formatters": {
        "default": {"format": "%(asctime)s %(levelname)s %(name)s : %(message)s", "datefmt": "%H:%M:%S"},
    },
    "handlers": {
        "default": {
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stderr",
            "formatter": "default",
            "filters": ["no_traceback"],
        },
    },
    "loggers": {
        "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
        "uvicorn.error": {"level": "INFO"},
        # Coupé (et `access_log=False`) : sa ligne contient la chaîne de requête et l'adresse du client.
        "uvicorn.access": {"level": "WARNING", "propagate": False},
        "auchan_drive": {"level": "INFO"},
    },
    "root": {"handlers": ["default"], "level": "WARNING"},
}

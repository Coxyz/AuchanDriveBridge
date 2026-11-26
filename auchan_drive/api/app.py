"""Application FastAPI : jeton Bearer, cache mémoire, erreurs uniformes, routes `/v1`.

Pas de documentation interactive publique (`/docs`, `/openapi.json`) : seule `GET /v1/health`
répond sans jeton.
"""

from __future__ import annotations

import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from .. import config
from ..auchan.client import AuchanClient
from ..auchan.transport import make_transport
from ..config import ApiSettings
from ..storage.db import Database
from ..worker import AuchanGateway
from .auth import require_token
from .cache import TTLCache
from .errors import install_error_handlers
from .routers import cart, favorites, health, loyalty, products, slots


def _build_gateway(settings: ApiSettings) -> tuple[AuchanGateway, Callable[[], None]]:
    """Passerelle de production : client HTTP du profil et base `state/<profil>.db`."""
    profile = config.Profile(settings.profile)
    db = Database(profile.db_file)
    clients: list[AuchanClient] = []

    def factory() -> AuchanClient:
        client = AuchanClient(make_transport("http", profile))
        clients.append(client)
        return client

    gateway = AuchanGateway(factory, db, max_cart_cents=settings.max_cart_cents)

    def close() -> None:
        for client in clients:
            client.transport.close()
        db.close()

    return gateway, close


def create_app(
    settings: ApiSettings,
    gateway: AuchanGateway | None = None,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> FastAPI:
    """Sans `gateway`, la construit depuis `settings.profile` et la démarre dans le `lifespan`
    (arrêtée à l'extinction). Une passerelle fournie (tests) n'est ni démarrée ni arrêtée ici.

    `clock` : horloge monotone du cache et de la limite de `/health?check=1` (injectée par les tests).
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if gateway is not None:
            yield
            return
        built, close = _build_gateway(settings)
        app.state.gateway = built
        built.start()
        try:
            yield
        finally:
            built.stop()
            close()

    app = FastAPI(
        title="AuchanDriveBridge",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.gateway = gateway
    app.state.cache = TTLCache(clock=clock)
    app.state.clock = clock
    app.state.check_lock = threading.Lock()
    app.state.last_check = None

    install_error_handlers(app)

    protected = [Depends(require_token)]
    app.include_router(health.router, prefix="/v1")
    for module in (products, cart, favorites, loyalty, slots):
        app.include_router(module.router, prefix="/v1", dependencies=protected)
    return app

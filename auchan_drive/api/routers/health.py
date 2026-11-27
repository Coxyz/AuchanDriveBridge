"""`GET /v1/health` : public, sans donnée personnelle ; n'appelle Auchan qu'avec `?check=1`."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .. import routers
from ..schemas import HealthOut
from . import get_gateway

router = APIRouter()

# Une route publique ne doit pas pouvoir faire marteler Auchan : au plus une vérification par minute.
CHECK_INTERVAL = 60.0


@router.get("/health", response_model=HealthOut)
def health(request: Request, check: bool = False) -> HealthOut:
    gateway = get_gateway(request)
    if check:
        state = request.app.state
        with state.check_lock:
            now = state.clock()
            if state.last_check is None or now - state.last_check >= CHECK_INTERVAL:
                state.last_check = now
                # Verrou occupé (longue synchro) : état courant, sans attendre ni vérifier.
                gateway.check_session(lock_timeout=routers.READ_LOCK_TIMEOUT)
    last = gateway.last_success
    return HealthOut(state=gateway.state.value, last_success=last.isoformat() if last is not None else None)

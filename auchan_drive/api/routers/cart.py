"""Panier : lecture (cache 1 min) et écritures en tâches asynchrones (202 + `Location`).

Les écritures n'appellent pas Auchan : elles enregistrent une tâche que le worker exécute. Le cache
du panier est invalidé à la fin de la tâche (voir `create_app`), pas ici. Aucune route ne passe
commande, ne paie ni ne réserve de créneau.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Path, Request, Response

from ...storage.jobs import Job
from ...worker import JobKind
from ..cache import TTL_CART
from ..schemas import CartOut, JobAcceptedOut, SetItemIn, SyncIn, cart_out
from . import cached_read, get_gateway

router = APIRouter()

CART_KEY = "cart"

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=100)]


@router.get("/cart", response_model=CartOut)
def get_cart(request: Request) -> CartOut:
    return cached_read(request, CART_KEY, TTL_CART, lambda c: c.cart.get(), cart_out)


def _accepted(request: Request, response: Response, kind: JobKind, payload: dict, key: str | None) -> JobAcceptedOut:
    job: Job = get_gateway(request).submit(kind, payload, key)
    response.headers["Location"] = f"/v1/jobs/{job.id}"
    return JobAcceptedOut(job_id=job.id, status=job.status.value)


@router.put("/cart/items/{product_id}", status_code=202, response_model=JobAcceptedOut)
def set_item(
    request: Request,
    response: Response,
    product_id: Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,100}$")],
    body: SetItemIn,
    idempotency_key: IdempotencyKey = None,
) -> JobAcceptedOut:
    """Quantité cible d'une ligne (0 = retirer). Plafond par ligne vérifié tout de suite (422)."""
    payload = {"product_id": product_id, "offer_id": body.offer_id, "quantity": body.quantity, "force": body.force}
    return _accepted(request, response, "set_item", payload, idempotency_key)


@router.post("/cart/sync", status_code=202, response_model=JobAcceptedOut)
def sync(request: Request, response: Response, body: SyncIn, idempotency_key: IdempotencyKey = None) -> JobAcceptedOut:
    """Monte le panier aux quantités de la liste (jamais de baisse ni de retrait)."""
    payload = {"items": [{"label": i.label, "quantity": i.quantity} for i in body.items]}
    return _accepted(request, response, "sync", payload, idempotency_key)

"""Lecture du panier (les écritures passent par des tâches, voir Tâche 15)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from ..cache import TTL_CART
from ..schemas import CartOut, cart_out
from . import cached_read

router = APIRouter()

CART_KEY = "cart"


@router.get("/cart", response_model=CartOut)
def get_cart(request: Request) -> CartOut:
    return cached_read(request, CART_KEY, TTL_CART, lambda c: c.cart.get(), cart_out)

"""Fidélité : cagnotte, bons, défis (numéro de carte masqué seulement)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from ..cache import TTL_LOYALTY
from ..schemas import LoyaltyOut, loyalty_out
from . import cached_read

router = APIRouter()


@router.get("/loyalty", response_model=LoyaltyOut)
def get_loyalty(request: Request) -> LoyaltyOut:
    return cached_read(request, "loyalty", TTL_LOYALTY, lambda c: c.account.loyalty(full=True), loyalty_out)

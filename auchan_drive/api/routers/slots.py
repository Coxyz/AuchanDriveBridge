"""Prochain créneau, en lecture seule. AUCUNE route de réservation (règle impérative)."""

from __future__ import annotations

from fastapi import APIRouter, Request

from ..cache import TTL_SLOT
from ..schemas import NextSlotOut, next_slot_out
from . import cached_read

router = APIRouter(prefix="/slots")


@router.get("/next", response_model=NextSlotOut)
def next_slot(request: Request) -> NextSlotOut:
    return cached_read(request, "slot:next", TTL_SLOT, lambda c: c.account.next_slot(), next_slot_out)

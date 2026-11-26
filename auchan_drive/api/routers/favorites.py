"""Produits préférés, par rayon."""

from __future__ import annotations

from fastapi import APIRouter, Request

from ..cache import TTL_FAVORITES
from ..schemas import FavoritesOut, favorites_out
from . import cached_read

router = APIRouter()


@router.get("/favorites", response_model=FavoritesOut)
def get_favorites(request: Request) -> FavoritesOut:
    return cached_read(request, "favorites", TTL_FAVORITES, lambda c: c.catalog.favorites(), favorites_out)

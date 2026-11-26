"""Recherche et fiche produit."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request

from ..cache import TTL_PRODUCT, TTL_SEARCH
from ..schemas import ProductDetailsOut, SearchOut, product_details_out, search_out
from . import cached_read

router = APIRouter(prefix="/products")


@router.get("/search", response_model=SearchOut)
def search(request: Request, q: Annotated[str, Query(min_length=2, max_length=100)]) -> SearchOut:
    text = " ".join(q.split())
    if len(text) < 2:
        raise HTTPException(422, "q : 2 caractères au moins (hors espaces)")
    key = f"search:{text.lower()}"
    return cached_read(request, key, TTL_SEARCH, lambda c: c.catalog.search(text), lambda r: search_out(text, r))


@router.get("/{ref}", response_model=ProductDetailsOut)
def product(request: Request, ref: Annotated[str, Path(pattern=r"^[Cc]\d{1,15}$")]) -> ProductDetailsOut:
    ref = ref.upper()
    return cached_read(request, f"product:{ref}", TTL_PRODUCT, lambda c: c.catalog.product(ref), product_details_out)

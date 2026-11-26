"""Table locale libellé → produit (SQLite seulement, aucun appel à Auchan).

Le libellé du chemin est normalisé côté serveur (`Lait%20` → clé `lait`), comme à la synchro.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, Response

from ...domain.sync import Mapping, normalize_label
from ..schemas import LABEL_MAX, MappingIn, MappingOut, mapping_out
from . import get_gateway

router = APIRouter(prefix="/mappings")

Label = Annotated[str, Path(min_length=1, max_length=LABEL_MAX)]


def _key(label: str) -> str:
    key = normalize_label(label)
    if not key:
        raise HTTPException(422, "label : libellé vide")
    return key


@router.get("", response_model=list[MappingOut])
def list_mappings(request: Request) -> list[MappingOut]:
    stored = get_gateway(request).mappings.all()
    return [mapping_out(stored[key]) for key in sorted(stored)]


@router.put("/{label}", response_model=MappingOut)
def put_mapping(request: Request, label: Label, body: MappingIn) -> MappingOut:
    """Enregistre (ou remplace) la correspondance ; elle n'est plus périmée."""
    key = _key(label)
    repo = get_gateway(request).mappings
    repo.put(
        Mapping(
            label=key,
            product_ref=body.product_ref,
            product_id=body.product_id,
            offer_id=body.offer_id,
            name=body.name,
            default_qty=body.default_qty,
            unit_price_cents=body.unit_price_cents,
        )
    )
    stored = repo.get(key)
    assert stored is not None
    return mapping_out(stored)


@router.delete("/{label}", status_code=204, response_class=Response)
def delete_mapping(request: Request, label: Label) -> Response:
    if not get_gateway(request).mappings.delete(_key(label)):
        raise HTTPException(404, "correspondance inconnue")
    return Response(status_code=204)

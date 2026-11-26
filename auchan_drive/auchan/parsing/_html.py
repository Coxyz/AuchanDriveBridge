"""Petits outils communs au parsing HTML (texte, montants, référence produit)."""

from __future__ import annotations

import re

from bs4 import Tag

from ...domain.models import Money

REF_RE = re.compile(r"/pr-(C\d+)")
_EURO_RE = re.compile(r"(\d+(?:[  ]\d{3})*(?:,\d{1,2})?)\s*€")


def text(el: Tag | None) -> str | None:
    if el is None:
        return None
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)) or None


def price_cents(raw: str | None) -> Money | None:
    if not raw:
        return None
    try:
        return Money(round(float(raw.replace(",", ".").replace(" ", "").replace(" ", "")) * 100))
    except ValueError:
        return None


def euros(value: str | None) -> Money | None:
    match = _EURO_RE.search(value or "")
    return price_cents(match.group(1)) if match else None

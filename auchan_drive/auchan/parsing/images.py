"""Images produit : CDN public cdn.auchan.fr (sans cookies)."""

from __future__ import annotations

import re

MEDIA_RE = re.compile(r"cdn\.auchan\.fr/media/([A-Za-z0-9_]+)/")
CDN_MEDIA = "https://cdn.auchan.fr/media/{id}/B2CD/"


def image_url(media_id: str, width: int | None = None, fmt: str = "jpg") -> str:
    """URL d'une image produit. Sans `width` : l'image d'origine en JPEG.

    `fmt` : « jpg » ou « rw » (WebP, plus léger).
    """
    base = CDN_MEDIA.format(id=media_id)
    if width is None:
        return base
    return f"{base}?width={width}&height={width}&fit=pad&quality=90&format={fmt}"


def media_ids(fragment: str) -> list[str]:
    """Identifiants d'images CDN, dans l'ordre d'apparition, sans doublon."""
    return list(dict.fromkeys(MEDIA_RE.findall(fragment)))

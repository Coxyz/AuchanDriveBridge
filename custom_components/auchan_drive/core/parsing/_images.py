"""Images produit : CDN public cdn.auchan.fr (sans cookies)."""

from __future__ import annotations

import re

_MEDIA_RE = re.compile(r"cdn\.auchan\.fr/media/([A-Za-z0-9_]+)/")
_CDN_MEDIA = "https://cdn.auchan.fr/media/{id}/B2CD/"


def image_url(media_id: str) -> str:
    """URL de l'image d'origine d'un média du CDN public."""
    return _CDN_MEDIA.format(id=media_id)


def media_ids(fragment: str) -> list[str]:
    """Identifiants d'images CDN, dans l'ordre d'apparition, sans doublon."""
    return list(dict.fromkeys(_MEDIA_RE.findall(fragment)))


def product_image(fragment: str) -> str | None:
    """Photo du produit d'une vignette HTML : le 1er média `…PRIMARY…`.

    Les vignettes commencent souvent par des pictogrammes (labels, origine : `PICTOSTEP…`, en SVG) : ce ne sont
    pas des photos du produit. Sans média PRIMARY, aucune image (la carte affiche sa vignette de repli).
    """
    return next((image_url(m) for m in media_ids(fragment) if "PRIMARY" in m), None)

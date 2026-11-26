"""Prochain créneau : fragment /fragment/slot?displayMode=JOURNEY_BUTTON."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ...domain.models import NextSlot
from ._html import text as _text

_PREFIX_RE = re.compile(r"^D[èe]s\s+", re.IGNORECASE)


def parse_next_slot(fragment_html: str) -> NextSlot | None:
    """Lit le texte « Dès Jeudi 26 novembre 17:30 » de `.slot-selector__status`.

    `text` est le texte tel qu'affiché. `starts_at` est la partie lisible après « Dès »
    (« Jeudi 26 novembre 17:30 »), telle quelle : le site n'affiche pas l'année, on ne l'invente
    pas et on ne produit donc pas de date ISO. `starts_at` vaut None si cette partie ne contient
    aucun chiffre (par ex. « Dès demain »). Aucun créneau annoncé dans le fragment : None.
    """
    status = BeautifulSoup(fragment_html, "html.parser").select_one(".slot-selector__status")
    shown = _text(status)
    if not shown:
        return None
    readable = _PREFIX_RE.sub("", shown)
    return NextSlot(text=shown, starts_at=readable if re.search(r"\d", readable) else None)

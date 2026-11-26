"""Prochain créneau : fragment /fragment/slot?displayMode=JOURNEY_BUTTON."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ...domain.errors import SchemaChanged
from ...domain.models import NextSlot
from ._html import text as _text

_PREFIX_RE = re.compile(r"^D[èe]s\s+", re.IGNORECASE)


def parse_next_slot(fragment_html: str) -> NextSlot | None:
    """Lit le texte « Dès Jeudi 26 novembre 17:30 » de `.slot-selector__status`.

    `text` est le texte tel qu'affiché. `starts_at` est la partie lisible après « Dès »
    (« Jeudi 26 novembre 17:30 »), telle quelle : le site n'affiche pas l'année, on ne l'invente
    pas et on ne produit donc pas de date ISO. `starts_at` vaut None si cette partie ne contient
    aucun chiffre (par ex. « Dès demain »). Conteneur présent sans statut : None (aucun créneau annoncé).
    Conteneur absent (page de login, challenge, sélecteur renommé, chaîne vide) : SchemaChanged.
    `starts_at` n'est rempli que si le préfixe « Dès » est présent.
    """
    soup = BeautifulSoup(fragment_html, "html.parser")
    if soup.select_one(".slot-selector__container") is None:
        raise SchemaChanged("créneau : conteneur .slot-selector__container introuvable (le site a peut-être changé)")
    shown = _text(soup.select_one(".slot-selector__status"))
    if not shown:
        return None
    readable = _PREFIX_RE.sub("", shown)
    has_prefix = readable != shown
    return NextSlot(text=shown, starts_at=readable if has_prefix and re.search(r"\d", readable) else None)

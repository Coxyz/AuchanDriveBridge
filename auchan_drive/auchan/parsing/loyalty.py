"""Fidélité Waaoh! : fragment /client/accueil/loyalty-infos et page /fidelite/accueil."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ...domain.errors import SchemaChanged
from ...domain.models import Loyalty
from ._html import euros as _euros
from ._html import text as _text


def _mask(number: str | None) -> str | None:
    return f"…{number[-4:]}" if number and len(number) > 4 else number


def parse_loyalty(infos_html: str, page_html: str | None = None) -> Loyalty:
    """`infos_html` : fragment /client/accueil/loyalty-infos ; `page_html` : /fidelite/accueil (optionnel)."""
    infos = BeautifulSoup(infos_html, "html.parser")
    text = _text(infos) or ""
    amount = infos.select_one(".t-myLoyalty__amount")
    date = re.search(r"cagnotte au (\d{2}/\d{2}/\d{4})", text)
    card = re.search(r"N°\s*(\d{8,})", text)
    loyalty = Loyalty(
        balance=_euros(_text(amount) or text),
        balance_date=date.group(1) if date else None,
        expires=None,
        card_number_masked=_mask(card.group(1) if card else None),
        vouchers_to_activate=None,
        vouchers_savings=None,
        challenges_balance=None,
        challenges_progress=None,
        challenges_until=None,
    )
    if loyalty.balance is None and len(infos_html) > 500:
        raise SchemaChanged("fidélité : montant de la cagnotte introuvable (le site a peut-être changé)")
    if not page_html:
        return loyalty

    page = BeautifulSoup(page_html, "html.parser")
    for tag in page.select("script, style, svg"):
        tag.decompose()
    page_text = _text(page) or ""
    expires = re.search(r"Jusqu.au (\d{2}/\d{2}/\d{2,4})", page_text)
    loyalty.expires = expires.group(1) if expires else None
    summary = page.select_one(".vouchers-summary")
    if summary is not None:
        count = re.search(r"(\d+)\s+bons?", _text(summary) or "")
        loyalty.vouchers_to_activate = int(count.group(1)) if count else None
        loyalty.vouchers_savings = _euros(_text(summary.select_one(".vouchers-summary__amount")))
    challenge = page.select_one(".challenges-card")
    if challenge is not None:
        ctext = _text(challenge) or ""
        loyalty.challenges_balance = _euros(_text(challenge.select_one(".challenges-card__amount")))
        progress = re.search(r"(\d+\s*/\s*\d+)", _text(challenge.select_one(".challenges-card__progress")) or ctext)
        until = re.search(r"Jusqu.au (\d{2}/\d{2}/\d{2,4})", ctext)
        loyalty.challenges_progress = progress.group(1) if progress else None
        loyalty.challenges_until = until.group(1) if until else None
    return loyalty

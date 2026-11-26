"""Fidélité Waaoh! : fragment /client/accueil/loyalty-infos et page /fidelite/accueil."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ...domain.errors import SchemaChanged
from ...domain.models import Loyalty, Money
from ._html import euros as _euros
from ._html import text as _text

_ADD_CARD = "/fidelite/ma-carte/ajouter"  # lien « Ajouter une carte de fidélité » de l'encart vide


def _mask(number: str | None) -> str | None:
    return f"…{number[-4:]}" if number and len(number) > 4 else number


def _balance(infos: BeautifulSoup, infos_html: str, has_card: bool) -> Money | None:
    """Montant de la cagnotte, lu UNIQUEMENT dans `.t-myLoyalty__amount` (jamais un « x,xx € » pris au hasard).

    Sans carte (encart « Ajouter une carte ») : None. Carte affichée mais montant absent ou
    illisible, ou fragment inconnu : SchemaChanged.
    """
    amount = infos.select_one(".t-myLoyalty__amount")
    if amount is not None:
        balance = _euros(_text(amount))
        if balance is None:
            raise SchemaChanged("fidélité : montant de la cagnotte illisible (le site a peut-être changé)")
        return balance
    if has_card:
        raise SchemaChanged("fidélité : montant de la cagnotte introuvable (le site a peut-être changé)")
    no_card = infos.select_one(".m-emptyBox") is not None or _ADD_CARD in infos_html
    if not no_card and len(infos_html) > 500:
        raise SchemaChanged("fidélité : ni cagnotte ni état « sans carte » reconnus (le site a peut-être changé)")
    return None


def parse_loyalty(infos_html: str, page_html: str | None = None) -> Loyalty:
    """`infos_html` : fragment /client/accueil/loyalty-infos ; `page_html` : /fidelite/accueil (optionnel).

    Compte sans carte de fidélité : `balance` et `card_number_masked` valent None.
    """
    infos = BeautifulSoup(infos_html, "html.parser")
    text = _text(infos) or ""
    date = re.search(r"cagnotte au (\d{2}/\d{2}/\d{4})", text)
    card = re.search(r"N°\s*(\d{8,})", text)
    has_card = card is not None or infos.select_one(".t-myLoyalty") is not None
    loyalty = Loyalty(
        balance=_balance(infos, infos_html, has_card),
        balance_date=date.group(1) if date else None,
        expires=None,
        card_number_masked=_mask(card.group(1) if card else None),
        vouchers_to_activate=None,
        vouchers_savings=None,
        challenges_balance=None,
        challenges_progress=None,
        challenges_until=None,
    )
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

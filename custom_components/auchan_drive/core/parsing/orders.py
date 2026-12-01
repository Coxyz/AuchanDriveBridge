"""Historique des commandes (HTML `/client/mes-commandes`) : identifiant, état et date de chaque commande.

Ne lit ni montant ni adresse : seulement de quoi savoir quelles commandes existent, de quand elles datent et où elles
en sont.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from bs4 import BeautifulSoup

from ..models import OrderHistory, OrderSummary

# « /customer/async/orders/details/AROM-<n>/<n>/false » ou « /client/mes-commandes/AROM-<n>/<n> ».
_FETCH_RE = re.compile(r"/orders/details/(AROM-\d+)(?:/|$)")
_LINK_RE = re.compile(r"/client/mes-commandes/(AROM-\d+)(?:/|$)")
# Référence : « Commande n° 000000001 du 1 janvier 2026 » (« 1er » accepté) ; lue sans accents ni casse.
_DATE_RE = re.compile(r"\bdu\s+(\d{1,2})(?:er)?\s+([a-z]+)\s+(\d{4})\b")
_MOIS = {
    nom: numero
    for numero, nom in enumerate(
        (
            "janvier",
            "fevrier",
            "mars",
            "avril",
            "mai",
            "juin",
            "juillet",
            "aout",
            "septembre",
            "octobre",
            "novembre",
            "decembre",
        ),
        start=1,
    )
}


def sans_accents(texte: str) -> str:
    """Minuscules, sans accents (« Août » → « aout », « ANNULÉE » → « annulee »)."""
    decompose = unicodedata.normalize("NFKD", texte)
    return "".join(c for c in decompose if not unicodedata.combining(c)).casefold()


def parse_order_date(reference: str) -> date | None:
    """Date de la référence d'une commande ; None si elle manque ou n'est pas une date valide."""
    match = _DATE_RE.search(sans_accents(reference))
    if match is None or (mois := _MOIS.get(match.group(2))) is None:
        return None
    try:
        return date(int(match.group(3)), mois, int(match.group(1)))
    except ValueError:
        return None


def parse_orders(html: str) -> OrderHistory:
    """Page non reconnue → `OrderHistory([], unknown=True)`, jamais d'exception : l'appelant décide quoi en faire."""
    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one(".t-orders") is None:
        return OrderHistory([], unknown=True)

    orders: list[OrderSummary] = []
    seen: set[str] = set()
    for item in soup.select("li.t-orders__item"):
        match = _FETCH_RE.search(item.get("data-fetch") or "")
        if match is None:
            link = item.select_one('a[href*="/client/mes-commandes/AROM-"]')
            match = _LINK_RE.search(link.get("href") or "") if link else None
        if match is None or match.group(1) in seen:
            continue
        seen.add(match.group(1))
        state_el = item.select_one(".a-simplifiedState__label")
        state = state_el.get_text(" ", strip=True) if state_el else None
        reference_el = item.select_one(".p-order__reference")
        jour = parse_order_date(reference_el.get_text(" ", strip=True)) if reference_el else None
        orders.append(OrderSummary(order_id=match.group(1), state=state or None, date=jour))

    if orders:
        return OrderHistory(orders)
    if soup.select_one(".t-orders__empty, .o-noOrders") is not None:
        return OrderHistory([])
    # Section présente mais ni commande lisible ni page vide : structure inconnue.
    return OrderHistory([], unknown=True)

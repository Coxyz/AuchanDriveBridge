"""Historique des commandes (lecture seule).

GET  /client/mes-commandes?days=<n>   commandes des n derniers jours (HTML)
"""

from __future__ import annotations

from .models import OrderHistory
from .parsing.orders import parse_orders
from .transport import HttpTransport, get_page


class OrdersApi:
    def __init__(self, t: HttpTransport):
        self.t = t

    def recent(self, days: int = 10) -> OrderHistory:
        """Commandes des `days` derniers jours ; page non reconnue → `OrderHistory([], unknown=True)`."""
        return parse_orders(get_page(self.t, f"/client/mes-commandes?days={int(days)}").text)

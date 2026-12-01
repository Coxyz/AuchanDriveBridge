"""Façade du client Auchan Drive.

Les sous-API partagent le même transport et la même session (l'état de connexion n'est
lu qu'une fois). Routes utilisées : voir chaque module et docs/API.md.
"""

from __future__ import annotations

from .account import AccountApi
from .cart import CartApi
from .catalog import CatalogApi
from .lists import ListsApi
from .orders import OrdersApi
from .session import SessionApi
from .transport import HttpTransport


class AuchanClient:
    def __init__(self, transport: HttpTransport):
        self.transport = transport
        self.session = SessionApi(transport)
        self.account = AccountApi(transport)
        self.cart = CartApi(transport, self.session)
        self.catalog = CatalogApi(transport)
        self.lists = ListsApi(transport)
        self.orders = OrdersApi(transport)

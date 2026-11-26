"""Façade de l'adaptateur Auchan Drive, indépendante du transport (HTTP pur ou navigateur).

Les sous-API partagent le même transport et la même session (l'état de connexion n'est
lu qu'une fois). Routes utilisées : voir chaque module et docs/API.md.
"""

from __future__ import annotations

from .account import AccountApi
from .cart import CartApi
from .catalog import CatalogApi
from .session import SessionApi
from .transport import Transport


class AuchanClient:
    def __init__(self, transport: Transport):
        self.transport = transport
        self.session = SessionApi(transport)
        self.account = AccountApi(transport, self.session)
        self.catalog = CatalogApi(transport, self.account)
        self.cart = CartApi(transport, self.session)

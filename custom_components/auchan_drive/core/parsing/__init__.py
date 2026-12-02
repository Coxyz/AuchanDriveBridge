"""Parsing des réponses du site, une page (ou une route JSON) par module.

Règle : on échoue BRUYAMMENT (SchemaChanged) si un champ ou une structure indispensable
disparaît, plutôt que de renvoyer un résultat vide en silence.
"""

from .cart import parse_cart
from .lists import parse_list_products, parse_lists
from .loyalty import parse_loyalty
from .orders import parse_orders
from .product import parse_product, parse_product_reference
from .search import parse_search, parse_thumbnail
from .slot import parse_next_slot
from .store import parse_store

__all__ = [
    "parse_cart",
    "parse_list_products",
    "parse_lists",
    "parse_loyalty",
    "parse_next_slot",
    "parse_orders",
    "parse_product",
    "parse_product_reference",
    "parse_search",
    "parse_store",
    "parse_thumbnail",
]

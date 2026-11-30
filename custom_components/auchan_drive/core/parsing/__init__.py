"""Parsing des réponses du site, une page (ou une route JSON) par module.

Règle : on échoue BRUYAMMENT (SchemaChanged) si un champ ou une structure indispensable
disparaît, plutôt que de renvoyer un résultat vide en silence.
"""

from .cart import parse_cart
from .loyalty import parse_loyalty
from .slot import parse_next_slot
from .store import parse_store

__all__ = [
    "parse_cart",
    "parse_loyalty",
    "parse_next_slot",
    "parse_store",
]

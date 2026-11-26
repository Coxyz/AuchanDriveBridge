"""API HTTP (FastAPI) au-dessus de la passerelle Auchan : lectures en cache, écritures en tâches."""

from .app import create_app

__all__ = ["create_app"]

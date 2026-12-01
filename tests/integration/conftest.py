"""Fixtures des tests de l'intégration."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Home Assistant charge `custom_components/auchan_drive` dans chaque test."""
    return


# Faux client Auchan partagé (défini avec les tests des coordinateurs) : visible de tous les tests d'intégration.
from .test_coordinator import auchan  # noqa: E402, F401

# Liste de courses HA réelle (`todo.shopping_list`, en mémoire) et faux `set_quantity` de l'action `envoyer` : partagés
# par les tests des correspondances, de l'envoi et du suivi.
from .test_correspondances import liste  # noqa: E402, F401
from .test_envoyer import ecritures  # noqa: E402, F401

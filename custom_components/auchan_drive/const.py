"""Constantes de l'intégration Auchan Drive."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "auchan_drive"

# Clés de l'entrée de configuration : rien d'autre n'y est stocké (ni nom, ni e-mail, ni jeton).
CONF_COOKIES: Final = "cookies"
CONF_USER_AGENT: Final = "user_agent"

# Option de l'entrée posée par un blocage DataDome (horodatage ISO) : survit au redémarrage, retirée par la réparation.
OPT_BLOCKED: Final = "blocked"
# Problème à réparer (issue registry) : `datadome_<entry_id>`.
ISSUE_DATADOME: Final = "datadome"

# Intervalles de rafraîchissement.
CART_INTERVAL: Final = timedelta(minutes=10)
LOYALTY_INTERVAL: Final = timedelta(hours=6)
SLOT_INTERVAL: Final = timedelta(minutes=30)
KEEPALIVE_INTERVAL: Final = timedelta(minutes=30)
# Entretien de session : renouveler le jeton s'il expire avant le prochain entretien possible (au pire un intervalle
# d'entretien plus un intervalle de panier). Le jeton durant ~35 min, chaque entretien le renouvelle.
KEEPALIVE_MIN_REMAINING: Final = KEEPALIVE_INTERVAL + CART_INTERVAL

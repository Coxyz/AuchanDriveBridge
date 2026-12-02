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
# Réglages de l'entrée (options) : liste de courses HA (entity_id `todo.*`) et liste Auchan des favoris (list_id).
OPT_SHOPPING_LIST: Final = "liste_courses"
OPT_FAVORITES_LIST: Final = "liste_favoris"
# Valeur de `liste_favoris` pour « Mes produits préférés » d'Auchan (automatique, d'après les commandes) au lieu d'une
# liste du compte. Jamais un identifiant de liste (UUID) : pas de collision possible.
FAVORIS_AUTO: Final = "produits_preferes"
# Envoi automatique au panier des nouveaux articles de la liste de courses qui n'ont qu'un produit possible (booléen,
# absent = désactivé).
OPT_ENVOI_AUTO: Final = "envoi_auto"
# Plus de 5 articles nouveaux dans un même passage : aucun n'est envoyé (une dictée n'en ajoute qu'un ou deux ; au-delà,
# c'est une synchronisation ou un import, pas une demande).
ENVOI_AUTO_MAX_NOUVEAUX: Final = 5
# Problème à réparer (issue registry) : `datadome_<entry_id>`.
ISSUE_DATADOME: Final = "datadome"

# Intervalles de rafraîchissement.
CART_INTERVAL: Final = timedelta(minutes=10)
LOYALTY_INTERVAL: Final = timedelta(hours=6)
SLOT_INTERVAL: Final = timedelta(minutes=30)
FAVORITES_INTERVAL: Final = timedelta(hours=1)
# « Mes produits préférés » : ne change qu'avec les commandes, et une lecture coûte une requête par catégorie.
FAVORITES_AUTO_INTERVAL: Final = timedelta(hours=6)
KEEPALIVE_INTERVAL: Final = timedelta(minutes=30)
# Entretien de session : renouveler le jeton s'il expire avant le prochain entretien possible (au pire un intervalle
# d'entretien plus un intervalle de panier). Le jeton durant ~35 min, chaque entretien le renouvelle.
KEEPALIVE_MIN_REMAINING: Final = KEEPALIVE_INTERVAL + CART_INTERVAL

# Action « rechercher » : 10 produits au plus (ordre du site), réponse gardée 10 minutes par texte normalisé.
SEARCH_MAX_RESULTS: Final = 10
SEARCH_CACHE_TTL: Final = timedelta(minutes=10)
# Au plus 6 recherches envoyées à Auchan par minute et par entrée (le cache ne compte pas) : rythme humain.
SEARCH_MAX_PER_WINDOW: Final = 6
SEARCH_WINDOW: Final = timedelta(minutes=1)

# Vignettes : image du CDN public réduite (panier et recherche).
THUMBNAIL_QUERY: Final = "width=160&format=jpg"
# Images de la fiche produit (action « detail ») : plus grandes que les vignettes.
IMAGE_QUERY: Final = "width=600&format=jpg"

# Action « detail » : fiche gardée 1 heure par produit, 50 fiches au plus par entrée (les plus anciennes sortent).
DETAIL_CACHE_TTL: Final = timedelta(hours=1)
DETAIL_CACHE_MAX: Final = 50

# Fixtures de test

Toutes les fixtures ont été anonymisées par `scripts/anonymize.py` (prénom, nom, e-mail, identifiants,
jetons, numéros de carte de 16 à 19 chiffres). Les EAN (13 chiffres) et GTIN (14) restent intacts.

## Captures réelles (compte jetable `dev`, via `scripts/capture_fixtures.py`)

| Fichier | Source |
|---|---|
| `user_info.json` | `GET /auth/user-info` (jeton masqué) |
| `journey.json` | `GET /journey` |
| `search_lait.html` | `GET /recherche?text=lait` |
| `search_redirect.html` | `GET /recherche?text=lait demi-écrémé` (301 vers une page rayon) |
| `product.html` | `GET /pr-C1815434` (301 vers la fiche complète) |
| `cart.json` | `GET /cart` avec 2 lignes |
| `cart_empty.json` | `GET /cart` vide |
| `loyalty_infos.html` | `GET /client/accueil/loyalty-infos` : état « pas de carte de fidélité » |
| `loyalty_page.html` | `GET /fidelite/accueil` |
| `slot_fragment.html` | `GET /fragment/slot?displayMode=JOURNEY_BUTTON` |

## Fixtures SYNTHÉTIQUES (non capturées)

`favorites_page.html` et `favorites_fragment.html` sont **fabriquées à la main**. Sur Auchan, les
« produits préférés » se remplissent uniquement à partir des commandes passées : le compte jetable n'en
a pas, et commander est interdit.

- `favorites_page.html` : 2 rayons, dans la structure que lit `parse_favorites_page` (un rayon avec sa
  vignette, un rayon chargé en différé via `.js-favoriteLazy`).
- `favorites_fragment.html` : 3 vraies vignettes produit copiées de `search_lait.html`.

À vérifier un jour contre le vrai HTML d'un compte qui a des favoris. L'état **vide** (compte sans
commande), lui, a été relevé sur le compte `dev` le 27/11/2026 : `favorites_empty.html` en est une
reconstitution **minimale** (structure `.wishlist` / `.wishlist__tabs` / `.wishlist__content` et textes
de l'état vide recopiés de la page réelle, sans le reste de la page de ~150 Ko ni aucune donnée du compte).

`loyalty_infos_carte.html` et `loyalty_page_carte.html` sont aussi **synthétiques** : le compte jetable n'a
pas de carte de fidélité. Ils reproduisent la structure lue par `parse_loyalty` (cagnotte, date, numéro de
carte factice de 13 chiffres ; bons `.vouchers-summary`, défis `.challenges-card`). À vérifier contre le
vrai HTML d'un compte avec carte.

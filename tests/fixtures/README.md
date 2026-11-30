# Fixtures de test

Toutes les fixtures ont été anonymisées à la capture (prénom, nom, e-mail, identifiants, jetons, numéros de
carte de 16 à 19 chiffres), par un script du POC aujourd'hui retiré du dépôt. Les EAN (13 chiffres) et GTIN
(14) restent intacts.

## Captures réelles (compte jetable `dev`)

| Fichier | Source |
|---|---|
| `user_info.json` | `GET /auth/user-info` (jeton masqué) |
| `journey.json` | `GET /journey` |
| `cart.json` | `GET /cart` avec 2 lignes |
| `cart_empty.json` | `GET /cart` vide |
| `loyalty_infos.html` | `GET /client/accueil/loyalty-infos` : état « pas de carte de fidélité » |
| `loyalty_page.html` | `GET /fidelite/accueil` |
| `slot_fragment.html` | `GET /fragment/slot?displayMode=JOURNEY_BUTTON` |

## Fixtures SYNTHÉTIQUES (non capturées)

`loyalty_infos_carte.html` et `loyalty_page_carte.html` sont **synthétiques** : le compte jetable n'a
pas de carte de fidélité. Ils reproduisent la structure lue par `parse_loyalty` (cagnotte, date, numéro de
carte factice de 13 chiffres ; bons `.vouchers-summary`, défis `.challenges-card`). À vérifier contre le
vrai HTML d'un compte avec carte.

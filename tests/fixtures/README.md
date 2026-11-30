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
| `search_lait.html` | `GET /recherche?text=lait` (42 produits) ; clé `apiKey` de suivi remplacée par `FAUX` |
| `search_redirect.html` | page rayon atteinte par la redirection 301 de la recherche (36 produits) ; clé `apiKey` de suivi remplacée par `FAUX` |
| `search_vide.html` | `GET /recherche?text=zzqxwvkj` (anonyme), puis **vidée de ses vignettes** à la main (le site renvoie des résultats approchants même pour un mot absurde) ; clé `apiKey` de suivi remplacée par `FAUX`. Sert à tester « page de recherche sans résultat » |
| `slot_fragment.html` | `GET /fragment/slot?displayMode=JOURNEY_BUTTON` |

Dans les trois pages de recherche, la clé `apiKey` vaut `FAUX`, et le drive affiché dans l'en-tête
(`context-header__pos`) est « Auchan Drive Exemple », jamais celui du compte : `test_fixtures_de_recherche_anonymisees`
le vérifie.

## Fixtures SYNTHÉTIQUES (non capturées)

`loyalty_infos_carte.html` et `loyalty_page_carte.html` sont **synthétiques** : le compte jetable n'a
pas de carte de fidélité. Ils reproduisent la structure lue par `parse_loyalty` (cagnotte, date, numéro de
carte factice de 13 chiffres ; bons `.vouchers-summary`, défis `.challenges-card`). À vérifier contre le
vrai HTML d'un compte avec carte.

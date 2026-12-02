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

## Pages réduites (listes et commandes, 01/12/2026)

Produites par un script jetable hors dépôt à partir de captures brutes aussitôt supprimées. Chaque page ne garde
qu'un squelette (`<header>` avec `context-header__pos` = « Auchan Drive Exemple », sans prénom ni clé de suivi)
et la région utile, sans scripts, commentaires ni `srcset`.

| Fichier | Source | Anonymisation |
|---|---|---|
| `list_index.html` | `GET /client/mes-listes-de-courses` (compte `dev`), région `.wishlist` | identifiant de liste → `00000000-0000-4000-8000-000000000001` |
| `list_favoris.html` | `GET /client/mes-listes-de-courses/{id}` (compte `dev`, liste « Favoris », 9 produits) | même identifiant factice ; notes et avis retirés ; produits, offres et prix (catalogue public) intacts |
| `orders_vide.html` | `GET /client/mes-commandes` sans commande (compte `dev`), région `.t-orders` | rien de personnel |
| `orders_liste.html` | `GET /client/mes-commandes` d'un compte avec commandes, région `.t-orders`, **3 commandes** gardées (2 « Retirée », 1 « Annulée ») | numéros `AROM-00000000{1,2,3}` / `10000000{n}`, dates → 01/01/2026, montants → 0,00 €, 1 article, lieu de retrait neutre ou vide, vignettes retirées |

`test_fixtures_listes_et_commandes_anonymisees` le vérifie : drive de l'en-tête, aucun prénom (bouton du compte),
aucune adresse e-mail, aucune clé `apiKey`, aucun numéro `AROM-` autre que les factices, aucun montant non nul ni
autre date dans les pages de commandes, identifiant de liste factice.

## Fixtures SYNTHÉTIQUES (non capturées)

`loyalty_infos_carte.html` et `loyalty_page_carte.html` sont **synthétiques** : le compte jetable n'a
pas de carte de fidélité. Ils reproduisent la structure lue par `parse_loyalty` (cagnotte, date, numéro de
carte factice de 13 chiffres ; bons `.vouchers-summary`, défis `.challenges-card`). Le 01/12/2026, la
cagnotte d'un vrai compte avec carte a été lue correctement par l'intégration : la structure synthétique tient.

« Mes produits préférés » (02/12/2026) : fixtures **synthétiques**, fabriquées par un script jetable hors dépôt à
partir des vignettes de `list_favoris.html` (compte `dev`, catalogue public), marquées
`data-list="frequent_products"`. Aucune valeur d'un vrai compte : la structure suit le relevé lecture seule décrit
dans `docs/API.md` (§ 9). En-tête `context-header__pos` = « Auchan Drive Exemple » ; contextes du drive
(`data-x-cms-active-contexts`) aux identifiants nuls (`GROCERY--00000000-0000-0000-0000-000000000000__PICK_UP,…`).

| Fichier | Contenu |
|---|---|
| `frequent_page.html` | `GET /client/mes-produits-preferes` : 2 produits rendus, 1 vignette sans `data-list` (ignorée), 2 catégories différées (`n06`, `n1203`) |
| `frequent_category.html` | `GET /wishlist/ajax/category/<id>` (fragment) : 3 produits, dont 1 déjà présent dans la page (doublon) |
| `frequent_vide.html` | page d'un compte sans commande : texte `edito` « L'option gain de temps ! », aucun produit ni catégorie |

`test_fixtures_produits_preferes_synthetiques` le vérifie : en-tête neutre, contextes nuls, aucune adresse e-mail ni
clé `apiKey`, produits repris de `list_favoris.html` seulement.

## Fiche produit (02/12/2026)

Réduites à la main depuis un relevé lecture seule (catalogue public seulement, aucune donnée du compte), hors dépôt.

| Fichier | Source | Réduction |
|---|---|---|
| `product_page.html` | `GET /pr-C1163407` → `/prix-bas-filets-de-poulet-blanc/pr-C1163407` : bloc `.product__wrapper` seul | scripts, liste des avis et carrousels d'autres produits retirés ; dans le bloc « Contact » (jamais rendu par l'intégration), adresse e-mail du service consommateurs → `service-client@exemple.invalid`, téléphone → `00.00.00.00.00` |
| `product_fragment.html` | `GET /product/<id>?productWrapperMode=COLUMN` (crest `product-renderer`) : vignette `article` | rien de personnel |

`test_fixtures_fiche_produit_anonymisees` le vérifie : aucune adresse e-mail autre que l'adresse neutre, ni clé
`apiKey`, ni en-tête du site (drive, prénom), ni numéro de carte, ni téléphone.

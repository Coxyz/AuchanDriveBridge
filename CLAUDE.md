# AuchanDriveBridge — contexte pour Claude

Intégration Home Assistant **non officielle** pour Auchan Drive (auchan.fr), installable par HACS :
`custom_components/auchan_drive/`. Liste « Panier Auchan » modifiable, cagnotte, prochain créneau, session ; depuis
la version **0.2.0** (fusionnée dans `main`, tag `v0.2.0`, essai réel fait le 30/11/2026) : attribut `lignes`
(détail du panier avec photos) et actions `auchan_drive.rechercher` / `auchan_drive.regler_quantite`.
Version **0.3.x** (tags `v0.3.0`, `v0.3.1`) : réglages de l'entrée (liste de courses `todo`, liste Auchan de favoris),
capteur « Correspondances », action `envoyer`, champ `favori` dans `rechercher`, suivi du panier (coche / décoche),
détection des commandes (vidage de la liste), logo dans `brand/` ; essai réel fait le 01/12/2026 (envoi d'un favori,
coche puis décoche au retrait). Version **0.4.0** (tag `v0.4.0`) : action `ajouter_favori` et champ `favori` dans
`lignes` (bouton « ☆ » de la carte personnelle) ; essai réel réussi le 01/12/2026. Version **0.5.0** (tag
`v0.5.0`, pas encore d'essai réel) : option `envoi_auto` (nouveaux articles `favori` envoyés seuls au panier,
événement `auchan_drive_envoi_auto`). Version **0.6.0** (branche `feat/produits-preferes`, pas encore d'essai réel) :
source des favoris au choix, « Mes produits préférés » d'Auchan (automatique, `liste_favoris` = `produits_preferes`)
**ou** une liste du compte, jamais les deux ; `ajouter_favori` refusé en automatique ; attribut `ajout_favori` du
capteur `articles_panier` (la carte personnelle cache le « ☆ »). Version **0.7.0** (branche `feat/fiche-produit`, pas
encore d'essai réel) : action `detail` (fiche produit, réponse seule, cache 1 h par produit) pour la fiche ouverte au
toucher d'un article dans la carte personnelle ; noms des champs de sa réponse stables désormais.
Statut : **la production est connectée au vrai compte de l'utilisateur depuis le 01/12/2026** (même drive qu'avant,
mêmes noms d'entités) ; journaux debug de l'intégration encore actifs en production (suivi des déconnexions). Le POC
(CLI, API FastAPI) a été supprimé : il reste dans l'historique git. Fusion dans `main`, push et tag : l'utilisateur les
autorise sans redemander (01/12/2026).

Une **carte de dashboard personnelle** (panier avec photos, − / +, recherche et ajout) existe dans l'installation de
l'utilisateur, **hors du dépôt** : elle s'appuie sur `lignes` et les deux actions. Ne pas l'ajouter au dépôt ; garder
stables les noms des champs de `lignes` et de la réponse de `rechercher`.

- Dépôt : `git@github.com:Coxyz/AuchanDriveBridge.git` (**public** depuis le 30/11/2026), branche `main`.
- Contexte privé de l'installation (chemins, machine, déploiement, outils) : `CLAUDE.local.md`, non versionné
  (ignoré par git). Ne jamais le recopier ici.
- Langue : **tout en français** (réponses, code, commentaires, docs, messages de commit,
  `translations/fr.json`) ; `translations/en.json` en anglais.
- Usage : [README.md](README.md). Routes du site : [docs/API.md](docs/API.md).

## Règles impératives (demandées par l'utilisateur)

1. **Ne jamais commander, payer ni réserver de créneau.** Entrer dans le checkout crée déjà un
   brouillon de commande (`POST api…/checkout/v1/orders`) : seulement sur demande explicite.
2. **Ne rien supprimer ni modifier de ce qui existe sur le compte** : panier, favoris, listes,
   carte de fidélité. C'est une règle de développement : elle protège le vrai compte pendant les
   tests ; le produit, lui, fait ce que l'utilisateur demande.
3. **Tout ajout fait pour un test** doit être noté, puis retiré à la fin. Relever le panier avant et
   après chaque test (liste « Panier Auchan » de l'instance HA de développement, ou un petit script jetable
   hors dépôt qui lit `client.cart.get()`). Un essai n'ajoute qu'un produit **absent** du panier, puis le retire.
4. **Ne pas forcer l'anti-bot** (DataDome) : pas de résolution de captcha, pas de plugin
   « stealth », garder un rythme humain (0,8 à 1,5 s entre deux requêtes). Un 403 DataDome →
   s'arrêter et demander un humain.
5. **Aucune donnée personnelle dans les fichiers versionnés** (adresse, nom, n° de carte,
   identifiants du compte, montants de cagnotte…). `state/` (cookies = accès au compte) et
   `captures/` ne sont **jamais** commités.
6. **`api.auchan.fr` n'est pas utilisé.** Un sous-agent qui voulait l'appeler avec la
   clé Gravitee extraite du JS a été bloqué par les permissions. L'utiliser (avec le Bearer
   de `/auth/user-info`) est une décision à prendre **avec l'utilisateur**.
7. Commit et push **seulement sur demande**. Commits signés (clé réglée dans la config locale du dépôt) ;
   commande de push et détails de signature : `CLAUDE.local.md`.

Le dépôt étant **public**, la règle 5 vaut aussi pour les journaux, les diagnostics HA, les attributs d'entités,
les rapports et les messages de commit.

## Ce qui est prouvé (HTTP pur, sans navigateur)

| Fonction | Comment | Statut |
|---|---|---|
| Connexion | `GET /auth/login/2F` (session neuve) → URL Keycloak + `&response_mode=fragment` ; l'utilisateur se connecte dans **son** navigateur et colle `https://www.auchan.fr/#state=…&code=…` ; HA rejoue `GET /auth/login/2F?auth_callback=1&state&session_state&code` avec la **même** session, puis `/auth/user-info` | ✅ (30/11, compte `dev`, dans HA) |
| Durée du code | moins de 75 s ; le `state` est lié au `connect.sid` de la session qui a démarré | ✅ mesuré |
| Entretien de session | `GET /auth/force-refresh` renouvelle le jeton (≈ 35 min) **et** le cookie `connect.sid` (24 h, glissant) | ✅ ; durée maximale côté Keycloak **inconnue** |
| Drive du compte | `GET /journey` | ✅ |
| Panier | `GET /cart` ; `POST /cart/update` en **quantité cible** ; retrait = `desiredQuantity: 0` **+ `id` de la ligne** (sinon 500) | ✅ |
| Fidélité | `GET /client/accueil/loyalty-infos` (crest) + `GET /fidelite/accueil` | ✅ ; cagnotte « avec carte » lue sur le vrai compte le 01/12 (fixtures `loyalty_*_carte.html` restées synthétiques) |
| Prochain créneau | `GET /fragment/slot?displayMode=JOURNEY_BUTTON` (crest `slot-renderer`, « Dès … ») | ✅ |
| Listes de courses du compte | `GET /client/mes-listes-de-courses` (HTML : `data-list-id`, `data-list-name`) ; `GET /client/mes-listes-de-courses/<id>` : produits en vignettes `product-thumbnail` marquées `data-list="shopping_list_detail"` (même structure que la recherche) ; fixtures anonymisées `list_*.html` | ✅ (30/11, compte `dev`, lecture seule) |
| Historique des commandes | `GET /client/mes-commandes?days=<n>` (HTML) : `li.t-orders__item` par commande, identifiant `AROM-<n>` (dans `data-fetch` ou le lien `/client/mes-commandes/AROM-<n>/<n>`), état `a-simplifiedState__label` (« Retirée », « Annulée » vus ; états en cours inconnus), date dans `p-order__reference` (« du <j> <mois> <aaaa> »), page vide `t-orders__empty` ; fixtures `orders_*.html` réduites et anonymisées (`orders_liste.html` tirée d'un vrai historique) | ✅ lecture seule ; **commande en cours non observée** |
| Ajout à une liste du compte | `GET /wishlist/modal/add-to-list?productId=<id>` (crest `wishlist-renderer`) rend le formulaire `formAddToList` (`action="/wishlist/ajax/list-add-item/"`, champs cachés `productId`, `wishlistId`) ; l'intégration envoie `POST /wishlist/ajax/list-add-item/` en `x-www-form-urlencoded` + `X-Requested-With` (`ListsApi.add_product`) ; réponse inconnue : 2xx = succès | ✅ (01/12, essai réel depuis HA : produit ajouté à la liste) ; corps de la réponse non exploité |
| « Mes produits préférés » (automatique) | `GET /client/mes-produits-preferes` (HTML) : vignettes `data-list="frequent_products"` dans `.wishlist__content`, catégories différées `div.js-favoriteLazy[data-category-id]`, contextes dans l'attribut `data-x-cms-active-contexts` ; puis par catégorie `GET /wishlist/ajax/category/<id>?activeContexts=<chaîne lue>&newFav=true` en crest `wishlist-renderer` (sans `activeContexts` → 400 ; sans crest → `<fragment>` non rendus) ; compte sans commande : texte `edito` seul ; fixtures `frequent_*.html` **synthétiques** | ✅ relevé lecture seule (02/12, compte avec commandes : une douzaine de requêtes par lecture) ; `ListsApi.frequent_products` pas encore essayé en réel |
| Fiche produit | `GET /pr-<référence>` → 301 vers `/<slug>/pr-<référence>`, HTML rendu par le serveur (bloc `.product__wrapper` : nom, marque, prix, galerie, Nutri-Score, note, description, caractéristiques, nutrition, « Réf / EAN ») ; référence d'une ligne du panier : vignette `GET /product/<id>?productWrapperMode=COLUMN` en crest `product-renderer`, lien `a[href*="/pr-"]` ; fixtures `product_page.html`, `product_fragment.html` réduites | ✅ relevé lecture seule (02/12) ; action `detail` pas encore essayée en réel |
| Liste des créneaux | `GET /slot/days/21?orderUuid&consignmentId` : exige un **brouillon de commande** | ⚠ effet de bord, non utilisé |
| Anti-bot | DataDome sur tout le site (`x-datadome: protected`) ; aucun blocage observé à faible volume | ✅ |

`/auth/silent-check-sso` (utilisé par le POC) exige les cookies Keycloak de `compte.auchan.fr` : l'intégration ne
les a pas et ne l'utilise pas.

## Architecture

```
custom_components/auchan_drive/
  __init__.py        async_setup_entry / unload : client créé dans l'exécuteur, drive lu une fois, coordinateurs
  manifest.json      domain auchan_drive, config_flow, iot_class cloud_polling, requirements beautifulsoup4
  const.py           DOMAIN, clés de l'entrée (cookies, user_agent), option `blocked`, intervalles
  config_flow.py     accueil (sans requête) → lien → étape `paste` (adresse collée) ; nouveau lien après chaque
                     échec ; ré-authentification (même compte : `unique_id` = SHA-256 tronqué du `rcw_id`,
                     un pseudonyme, pas une donnée anonyme) ; même compte ajouté de nouveau = cookies rafraîchis
  coordinator.py     AuchanRuntime (client, asyncio.Lock, 3 coordinateurs) ; `run()` : verrou, exécuteur,
                     erreurs → ConfigEntryAuthFailed / UpdateFailed (clés `exceptions.*`), DataDome → option
                     `blocked` + réparation ; session refusée → un entretien et l'appel rejoué, puis plus aucune
                     requête jusqu'à la ré-auth ; cookies renouvelés réécrits dans l'entrée (sauf si la ré-auth
                     les a remplacés entre-temps) ; `shared_pacer` : un Pacer par domaine (entrée + flux) ;
                     panier 10 min (+ entretien toutes les 30 min, renouvelle si < 40 min), fidélité 6 h,
                     créneau 30 min ; `FavoritesCoordinator` : liste du compte (1 h) ou « Mes produits préférés »
                     (`FAVORIS_AUTO`, `frequent_products`, 6 h) ; `runtime.ajout_favori` = une liste du compte réglée
  entity.py          entité de base (appareil « Auchan Drive <drive> », type service, translation_key)
  sensor.py          cagnotte, prochain_creneau, total_panier, articles_panier (somme des quantités) ;
                     articles_panier porte `lignes` (line_id, product_id, offer_id, nom, marque, conditionnement,
                     quantite, disponible, prix_unitaire, prix_total en €, image, favori) exclu de l'enregistreur
                     (`_unrecorded_attributes`), avec `ajout_favori` (bool, non enregistré : liste du compte réglée,
                     faux sans réglage ou en automatique) ; `favori` = produit dans les favoris du coordinateur (faux s'ils sont
                     inconnus), recalculé sans requête quand les favoris changent (le capteur écoute leur coordinateur)
  binary_sensor.py   session (connectivity, diagnostic ; off si la lecture du panier échoue ou si bloqué)
  todo.py            « Panier Auchan » : modifier « ×N » (≤ 12, ×0 retire), cocher / supprimer = retirer ;
                     pas de création
  services.py        actions du domaine (enregistrées dans `async_setup`, `config_entry_id` facultatif) :
                     `rechercher` (`texte` 2–100 car., réponse seule : `produits`, 10 au plus, indisponibles
                     compris ; `prix` nombre en €, `prix_mesure` texte au kilo/litre ; cache 10 min par texte
                     normalisé, refusé si bloqué ou session perdue) ; `regler_quantite` (`product_id`, `offer_id`,
                     `quantite` cible 0–12, 0 retire ; panier relu aussitôt) ; `detail` (`product_id`, `reference`
                     facultative, sinon lue dans la vignette ; réponse seule `formats.fiche` ; cache 1 h par
                     product_id, 50 au plus ; 404 ou vignette sans lien → `produit_introuvable` ; mêmes refus que
                     `rechercher`) ; services.yaml
  errors.py          traducteur d'erreurs partagé par la liste et les actions : `executer()` (= `run()` + erreurs
                     traduites, ré-auth, `bloque`), `verifier_disponible()`, `erreur_de_saisie()` ; pas de copie
  formats.py         prix en € et vignette d'image (`?width=160&format=jpg`), communs à `lignes` et `rechercher` ;
                     `fiche()` (réponse de `detail`, images `?width=600&format=jpg`)
  options (config_flow.py)  `AuchanDriveOptionsFlow` : `liste_courses` (entité `todo`, facultative, qui doit gérer
                     suppression et modification), `liste_favoris` (« Mes produits préférés (automatique) » en tête,
                     valeur `produits_preferes`, libellé traduit `selector.liste_favoris` ; ou une liste du compte,
                     « Favoris » proposée au premier réglage) et `envoi_auto` (booléen, clé posée seulement si activé) ; recharge l'entrée ; abandons traduits
  memoire.py         `Memoire` (`Store` par entrée) : `liens` {uid → produit, `coche_par_nous`}, `souvenirs` {libellé
                     normalisé → produit}, `commandes_vues`, `attente_commande`, `debut_fenetre`,
                     `dernier_panier_non_vide` (jour ; None si le dernier panier vu était vide), `liste_suivie`,
                     `articles_vus` (uid → libellé normalisé, vus par l'envoi automatique, None sans base ; ancienne
                     forme liste migrée) + `liste_articles_vus` + `libelles_precedents` ; `async_save`
                     différé ; écrite puis fermée au déchargement (après le verrou, sous `suivi_verrou`)
  correspondances.py `calculer()` pur : état `panier` / `favori` / `choix` / `aucun` par article ; `favori` seulement
                     s'il n'y a qu'un produit envoyable possible (un seul favori candidat, ou aucun et un souvenir) ;
                     deux ou plus (favoris, ou favori + souvenir différent) → `choix` ; souvenir en tête seulement
                     s'il est envoyable, puis les favoris candidats, sans doublon ; en `favori`, `produits[0]` = produit
                     envoyé
  suivi.py           `async_suivre` (auditeur du panier), coche / décoche des liens, détection de commande (dernier
                     panier vu non vide puis panier vide hors HA, en cours de route ou au chargement → attente ;
                     liste lue d'abord, puis `orders.recent()` ; commande nouvelle, non annulée, datée de la veille
                     du dernier panier non vide à aujourd'hui → cochés supprimés sauf ceux au panier ; sinon attente
                     1 h puis décochage ; liste / historique illisible ou suppression refusée : 24 h, rien supprimé ;
                     produit coché par nous sorti d'un panier non vide → une lecture de l'historique) ; décoché hors
                     commande → souvenir du libellé oublié s'il désigne ce produit (gardé si commandé) ; au plus une
                     lecture par mise à jour du panier ; `ecriture_ha` (coordinator) distingue les écritures de HA
  sensor.py (suite)  capteur `correspondances` (attribut `articles` non enregistré), recalculé sans requête Auchan
  services.py (suite) action `envoyer` (corps dans `async_envoyer`, partagé avec l'envoi automatique ; `uid`, produit
                     facultatif ; quantité max(actuelle, 1) ; lien + souvenir ;
                     article coché) ; `rechercher` met les favoris en tête (champ `favori`) ; `ajouter_favori`
                     (`product_id` → liste de l'option `liste_favoris` ; non réglée → `aucune_liste_favoris`, automatique →
                     `favoris_automatiques`, sans requête ; déjà favori → rien envoyé ; sinon `add_product` via `executer` (`echec_favori`), puis
                     une relecture du coordinateur des favoris)
  envoi_auto.py      option `envoi_auto` (`async_suivre_envoi_auto`, lancé au chargement si option + liste) : écoute la
                     liste et les favoris ; passage sous `runtime.envoi_auto_verrou` : sans base ou autre liste → base =
                     tous les uid, rien d'envoyé ; sinon uid inconnus `needs_action` dont le libellé n'était pas à faire au
                     passage précédent (sinon : ré-identifié, vu sans envoi) → vus (écrits) PUIS, si `favori`,
                     `services.async_envoyer` (le code de l'action `envoyer`) ; plus de 5 nouveaux → aucun envoi,
                     `ignore` ; bloqué, session
                     perdue ou favoris jamais lus → rien, rien de marqué vu ; échec journalisé (type), article vu ;
                     événement `auchan_drive_envoi_auto` {uid, libelle, resultat envoye|choix|aucun|echec|ignore} ; option
                     désactivée au chargement → base oubliée
  brand/             `icon.png`, `icon@2x.png` (logo servi par HA)
  repairs.py         réparation DataDome : « Valider » retire l'option `blocked` et recharge l'entrée
  diagnostics.py     diagnostics masqués (aucun cookie, aucune donnée du compte) ; `source_favoris`
                     (automatique / liste / None)
  strings.json, translations/fr.json, translations/en.json
  core/              cœur sans dépendance à HA (synchrone, httpx + BeautifulSoup) :
    transport.py     HttpTransport (cookies en mémoire, export/import), Pacer 0,8–1,5 s de la fin d'une
                     réponse au début de la suivante (redirections comprises), DataDome, en-têtes crest
    auth.py          start_login / finish_login (adresse collée), LoginError, account_fingerprint
    session.py       user_info, keep_alive (force-refresh)
    cart.py          CartApi (get, update groupé) ; cart_service.py : set_quantity (relit avant d'écrire)
    catalog.py       CatalogApi.search (`/recherche?text=`, suit les 301 vers une page rayon) ; product_reference
                     (vignette crest `product-renderer`) ; detail (`/pr-<réf>`, référence validée, sinon ValueError)
    lists.py         ListsApi (lists, products, add_product : POST formulaire, 2xx = succès, 401 → NotAuthenticated,
                     ≥ 400 → ApiError, autre → SchemaChanged ; frequent_products : page puis catégories, sans doublon) ; orders.py : OrdersApi.recent (jamais d'exception sur une page
                     inconnue : `OrderHistory(unknown=True)`) ; matching.py : normalize_label, candidates (pur)
    account.py       drive (/journey), fidélité, prochain créneau
    client.py        AuchanClient (façade) ; models.py, errors.py, limits.py (12 par ligne)
    parsing/         cart (JSON, image de la ligne), search, product (fiche : seul `.product__wrapper` est exigé),
                     lists, orders, loyalty, slot, store, _images, _html, _json
hacs.json            nom, render_readme, version minimale de HA (2026.10.0)
tests/               core/ (respx, fixtures) et integration/ (pytest-homeassistant-custom-component) ;
                     fixtures/ anonymisées (voir son README)
docs/API.md          routes du site
```

Règles : `core/` n'importe rien de Home Assistant ; tout appel au cœur passe par `hass.async_add_executor_job`,
sous le verrou de l'entrée (jamais deux requêtes vers Auchan en même temps) ; aucune réponse d'Auchan, aucun
cookie, aucune adresse collée dans les messages ni les journaux (type d'exception seulement).

## Commandes

```bash
uv sync                  # Python 3.14 ; pytest-homeassistant-custom-component 0.13.375 (HA 2026.10.4)
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

### Instance HA de développement (essai réel, compte `dev` seulement)

Tout **hors du dépôt**, dans `~/.cache/auchan-ha-dev` (il contiendra une session vivante) :

1. `uv venv ~/.cache/auchan-ha-dev/venv --python 3.14` puis
   `VIRTUAL_ENV=~/.cache/auchan-ha-dev/venv uv pip install homeassistant==2026.10.4 beautifulsoup4`.
2. Config `~/.cache/auchan-ha-dev/config` : lien symbolique `custom_components/auchan_drive` → le dossier du dépôt ;
   `configuration.yaml` minimal (`http: {server_host: 127.0.0.1, server_port: 8124}`, `api:`, `config:`,
   `onboarding:`, `auth:`, `repairs:`, `diagnostics:`, `logger` en debug pour `custom_components.auchan_drive`).
   Port **8124** pour ne jamais confondre avec un vrai HA. Le HA de production n'est jamais touché.
3. `~/.cache/auchan-ha-dev/venv/bin/hass -c ~/.cache/auchan-ha-dev/config` en tâche de fond.
4. Onboarding par l'API REST (`/api/onboarding/users` avec un mot de passe aléatoire généré à l'exécution, puis
   `core_config`, `analytics`, `integration`) ; jeton longue durée par le websocket, gardé dans un fichier `0600`
   hors dépôt.
5. Connexion : `POST /api/config/config_entries/flow {"handler": "auchan_drive"}`, valider l'accueil, lire le lien
   dans `description_placeholders.url` de l'étape `paste`, l'ouvrir dans un navigateur déjà connecté au
   compte `dev` (pas de captcha ; outil utilisé : voir `CLAUDE.local.md`), lire l'adresse finale, fermer l'onglet,
   soumettre `{"url": <adresse>}` **dans la minute**. Ne jamais afficher le lien,
   l'adresse, les cookies ni le jeton.
6. Liste : `todo.get_items` / `todo.update_item` sur `todo.auchan_drive_<drive>_panier_auchan` (attention :
   l'onboarding crée aussi `todo.shopping_list`), `homeassistant.update_entity` pour relire. Actions :
   `POST /api/services/auchan_drive/rechercher?return_response` (`{"texte": "lait"}` → `service_response.produits`),
   `POST /api/services/auchan_drive/regler_quantite` ; détail du panier dans l'attribut `lignes` de
   `sensor.auchan_drive_<drive>_articles_dans_le_panier`.
7. À la fin : panier `dev` vide, arrêt de `hass`, vérifier qu'aucun processus ne reste et que le port 8124 est
   fermé, puis `rm -rf ~/.cache/auchan-ha-dev`.

## Compte de développement

Compte `dev` : compte poubelle (sans commande, donc sans favori ni carte de fidélité), usage libre sauf règles 1, 4
et 5. **Tout essai sur le site se fait avec ce compte**, jamais avec le vrai. Laisser son panier vide après usage.

## Pièges connus

- Les fragments HTML exigent `Accept: application/crest` + `X-Crest-Renderer: <x>-renderer`, sinon 404.
- `httpx.Client` se crée dans l'exécuteur (chargement des certificats interdit dans la boucle de HA).
- L'onboarding d'une instance HA neuve crée aussi `todo.shopping_list` : viser la bonne entité `todo`.
- Essai réel : si le lien de connexion reste sur la page Keycloak (`compte.auchan.fr`, reCAPTCHA) au lieu de revenir
  sur `www.auchan.fr/#state=…&code=…`, le navigateur n'a plus de session Keycloak du compte `dev` (être connecté sur
  `www.auchan.fr` ne suffit pas). Ouvrir le lien du flux au premier plan, laisser un humain se connecter **dans cet
  onglet** (jamais de résolution de captcha), et qu'un script surveille l'onglet pour soumettre l'adresse de retour.
- `prix_total` d'une ligne déduit remises et bons : il peut être inférieur à `prix_unitaire`.
- Le navigateur utilisé pour les essais (voir `CLAUDE.local.md`) peut être connecté à un autre compte que `dev` :
  **vérifier le compte avant tout essai** réel (jamais d'essai avec le vrai).
- La **production utilise le vrai compte** : aucun essai par elle (actions, écritures) sans accord explicite de
  l'utilisateur ; les essais réels passent par l'instance HA de développement et le compte `dev`.
- **Déconnexions** observées (30/11 et 01/12) : elles suivent une connexion ou une déconnexion sur le site avec le même
  compte, qui semble fermer les autres sessions. Hypothèse en cours d'étude, pas de correctif.
- Pièges de la machine de développement (shell, hooks, outils) : `CLAUDE.local.md`.

## Ce qui reste à faire (par priorité)

1. **Détection d'une commande réelle** : à observer à la prochaine commande de l'utilisateur (état d'une commande en
   cours, date de `p-order__reference`, vidage de la liste Keep). Correctif éventuel ensuite.
2. **Déconnexions à comprendre** (30/11 et 01/12) : confirmer qu'une connexion ou une déconnexion sur le site avec le
   même compte ferme la session d'HA (journaux debug en production), puis décider d'un correctif ou d'une consigne ;
   couper ensuite les journaux debug.
3. **Durée de vie maximale de la session** : noter combien de jours la session tient avec l'entretien
   `force-refresh` avant de demander une ré-authentification.
4. **Essai réel de la 0.6.0** (« Mes produits préférés ») : la page et les catégories ne sont connues que par le
   relevé du 02/12 (fixtures synthétiques) ; vérifier la lecture complète et le nombre de produits, puis cacher le
   « ☆ » de la carte personnelle d'après `ajout_favori`.
5. **Essai réel de la 0.7.0** (action `detail`) : une ligne du panier (vignette puis fiche) et un résultat de
   recherche (fiche seule) ; vérifier un produit sans nutrition (frais) et un produit à plusieurs images.
6. Plus tard : plafond de montant (300 €), détail d'une commande (`/customer/ajax/order`), liste complète des
   créneaux (brouillon de commande : action explicite seulement), `api.auchan.fr` (règle 6), serveur MCP.

Écartés par l'utilisateur (01/12/2026) : notifications (une coupure se verra à l'usage), ajout libre dans la liste
« Panier Auchan » (la recherche de la carte et la liste de courses le couvrent). « Mes produits préférés » comme source
de favoris, d'abord écartée, a été retenue le 02/12/2026 (0.6.0), en alternative à une liste du compte.

## Historique

- POC HTTP pur puis API FastAPI (24–27/11/2026), fusionnés dans `main`, puis remplacés par l'intégration.
- 0.3.0 (liste de courses, favoris, commandes) : branche **`feat/keep-favoris`**, 5 tâches ; cartes personnelles hors
  dépôt (`tp-ext-auchan`, `tp-ext-keep-auchan`). 0.3.1 : souvenir oublié au retrait, choix dès deux produits possibles.
  0.4.0 : ajout aux favoris.
- Intégration : branche **`feat/integration-ha`** (7 tâches, dont l'essai réel dans HA le 30/11/2026). Conception
  et plan : hors dépôt (emplacement dans `CLAUDE.local.md`).

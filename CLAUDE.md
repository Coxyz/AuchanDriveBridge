# AuchanDriveBridge — contexte pour Claude

Intégration Home Assistant **non officielle** pour Auchan Drive (auchan.fr), installable par HACS :
`custom_components/auchan_drive/`. Liste « Panier Auchan » modifiable, cagnotte, prochain créneau, session ; depuis
la version **0.2.0** (fusionnée dans `main`, tag `v0.2.0`, essai réel fait le 30/11/2026) : attribut `lignes`
(détail du panier avec photos) et actions `auchan_drive.rechercher` / `auchan_drive.regler_quantite`.
Statut : intégration (0.1) fusionnée dans `main`, essayée de bout en bout le 30/11/2026 dans une instance HA de
développement avec le compte `dev`. Le POC (CLI, API FastAPI) a été supprimé : il reste dans l'historique git.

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
| Fidélité | `GET /client/accueil/loyalty-infos` (crest) + `GET /fidelite/accueil` | ✅ |
| Prochain créneau | `GET /fragment/slot?displayMode=JOURNEY_BUTTON` (crest `slot-renderer`, « Dès … ») | ✅ |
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
                     créneau 30 min
  entity.py          entité de base (appareil « Auchan Drive <drive> », type service, translation_key)
  sensor.py          cagnotte, prochain_creneau, total_panier, articles_panier (somme des quantités) ;
                     articles_panier porte `lignes` (line_id, product_id, offer_id, nom, marque, conditionnement,
                     quantite, disponible, prix_unitaire, prix_total en €, image) exclu de l'enregistreur
                     (`_unrecorded_attributes`)
  binary_sensor.py   session (connectivity, diagnostic ; off si la lecture du panier échoue ou si bloqué)
  todo.py            « Panier Auchan » : modifier « ×N » (≤ 12, ×0 retire), cocher / supprimer = retirer ;
                     pas de création
  services.py        actions du domaine (enregistrées dans `async_setup`, `config_entry_id` facultatif) :
                     `rechercher` (`texte` 2–100 car., réponse seule : `produits`, 10 au plus, indisponibles
                     compris ; `prix` nombre en €, `prix_mesure` texte au kilo/litre ; cache 10 min par texte
                     normalisé, refusé si bloqué ou session perdue) ; `regler_quantite` (`product_id`, `offer_id`,
                     `quantite` cible 0–12, 0 retire ; panier relu aussitôt) ; services.yaml
  errors.py          traducteur d'erreurs partagé par la liste et les actions : `executer()` (= `run()` + erreurs
                     traduites, ré-auth, `bloque`), `verifier_disponible()`, `erreur_de_saisie()` ; pas de copie
  formats.py         prix en € et vignette d'image (`?width=160&format=jpg`), communs à `lignes` et `rechercher`
  repairs.py         réparation DataDome : « Valider » retire l'option `blocked` et recharge l'entrée
  diagnostics.py     diagnostics masqués (aucun cookie, aucune donnée du compte)
  strings.json, translations/fr.json, translations/en.json
  core/              cœur sans dépendance à HA (synchrone, httpx + BeautifulSoup) :
    transport.py     HttpTransport (cookies en mémoire, export/import), Pacer 0,8–1,5 s de la fin d'une
                     réponse au début de la suivante (redirections comprises), DataDome, en-têtes crest
    auth.py          start_login / finish_login (adresse collée), LoginError, account_fingerprint
    session.py       user_info, keep_alive (force-refresh)
    cart.py          CartApi (get, update groupé) ; cart_service.py : set_quantity (relit avant d'écrire)
    catalog.py       CatalogApi.search (`/recherche?text=`, suit les 301 vers une page rayon)
    account.py       drive (/journey), fidélité, prochain créneau
    client.py        AuchanClient (façade) ; models.py, errors.py, limits.py (12 par ligne)
    parsing/         cart (JSON, image de la ligne), search, loyalty, slot, store, _images, _html, _json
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
- Pièges de la machine de développement (shell, hooks, outils) : `CLAUDE.local.md`.

## Ce qui reste à faire (par priorité)

1. **Mise à jour 0.2.0** en production **par l'utilisateur**, via HACS ; la carte personnelle est posée ensuite.
2. **Déploiement** en production **par l'utilisateur**, via HACS (dépôt personnalisé), puis connexion avec le
   vrai compte.
3. **Synchronisation d'une liste de courses** (une entité `todo` de Home Assistant) vers
   le panier : table de correspondances libellé → produit, propositions de produits, plafond de montant (300 €).
4. **Ajout libre** dans la liste « Panier Auchan » (taper « lait » pour l'ajouter) : dépend de la synchro.
5. **Notifications** actionnables : choix d'un produit, connexion humaine nécessaire, blocage DataDome.
6. **Fixtures synthétiques** : vérifier `tests/fixtures/loyalty_*_carte.html` (fidélité « avec carte ») contre le
   HTML réel du vrai compte, en **lecture seule**.
7. **Durée de vie maximale de la session** : noter combien de jours la session tient avec l'entretien
   `force-refresh` avant de demander une ré-authentification.
8. Plus tard : historique des commandes (`/client/mes-commandes`), liste complète des créneaux (brouillon de
   commande : action explicite seulement), `api.auchan.fr` (règle 6), serveur MCP.

## Historique

- POC HTTP pur puis API FastAPI (24–27/11/2026), fusionnés dans `main`, puis remplacés par l'intégration.
- Intégration : branche **`feat/integration-ha`** (7 tâches, dont l'essai réel dans HA le 30/11/2026). Conception
  et plan : hors dépôt (emplacement dans `CLAUDE.local.md`).

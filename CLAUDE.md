# AuchanDriveBridge — contexte pour Claude

API personnelle **non officielle** au-dessus d'Auchan Drive (auchan.fr), pour faire ses courses
par programme depuis Home Assistant. Statut : **preuve de faisabilité (POC) validée** sur un vrai
compte, le 24/11/2026 ; code réorganisé en couches et **API locale FastAPI** (`auchan serve`), essayée
sur le compte `dev` le 27/11/2026, fusionnée dans `main` et poussée le 27/11/2026.

- Dépôt : `git@github.com:Coxyz/AuchanDriveBridge.git` (**privé**), branche `main`.
- Dossier local : `/Users/alexandre/Documents/Dev/HomeAssistant/auchan-drive`.
- Langue : **tout en français** (réponses, commentaires, docs, messages de commit).
- Détail des routes du site : [docs/API.md](docs/API.md) (§10 : l'API locale). Usage : [README.md](README.md).

## Règles impératives (demandées par l'utilisateur)

1. **Ne jamais commander, payer ni réserver de créneau.** Entrer dans le checkout crée déjà un
   brouillon de commande (`POST api…/checkout/v1/orders`) : seulement sur demande explicite.
2. **Ne rien supprimer ni modifier de ce qui existe sur le compte** : panier, favoris, listes,
   carte de fidélité. C'est une règle de développement : elle protège le vrai compte pendant les
   tests ; le produit, lui, fait ce que l'utilisateur demande.
3. **Tout ajout fait pour un test** doit être noté, puis retiré à la fin. Comparer le panier
   avant et après chaque test (`uv run auchan cart`). `smoke` choisit un produit **absent** du
   panier, l'ajoute puis le retire.
4. **Ne pas forcer l'anti-bot** (DataDome) : pas de résolution de captcha, pas de plugin
   « stealth », garder un rythme humain (0,8 à 1,5 s entre deux requêtes). Un 403 DataDome →
   s'arrêter et demander un humain.
5. **Aucune donnée personnelle dans les fichiers versionnés** (adresse, nom, n° de carte,
   identifiants du compte, montants de cagnotte…). `state/` (cookies = accès au compte) et
   `captures/` ne sont **jamais** commités.
6. **`api.auchan.fr` n'est pas utilisé par le POC.** Un sous-agent qui voulait l'appeler avec la
   clé Gravitee extraite du JS a été bloqué par les permissions. L'utiliser (avec le Bearer
   de `/auth/user-info`) est une décision à prendre **avec l'utilisateur**.
7. Commit et push **seulement sur demande**. Commits signés avec la clé GPG `902A8A629A5460F9`,
   déjà réglée dans la config locale du dépôt (la clé globale `406DE4C8…` n'existe pas sur ce
   Mac). Push en HTTPS via `gh`, car `github.com` n'est pas dans `known_hosts` :
   `git -c credential.helper= -c 'credential.helper=!gh auth git-credential' -c 'url.https://github.com/.insteadOf=git@github.com:' push origin main`

## Ce qui est prouvé (tout en HTTP pur, sans navigateur)

| Fonction | Comment | Statut |
|---|---|---|
| Session | Cookies Keycloak de `compte.auchan.fr` + `GET /auth/silent-check-sso` (OIDC `prompt=none`) → nouvelle session www, sans mot de passe ni captcha | ✅ |
| Drive du compte | `GET /journey` (enregistré côté serveur) | ✅ |
| Recherche | `GET /recherche?text=` (HTML). **Suivre les 301** : certains mots-clés redirigent vers une page rayon | ✅ |
| Panier | `GET /cart` (sans `cartId` une fois connecté) ; `POST /cart/update` en **quantité cible** ; retrait = `desiredQuantity: 0` **+ `id` de la ligne** (sinon erreur 500) | ✅ |
| Fiche produit | `GET /pr-C1815434` → 301 vers `/{slug}/pr-{ref}` ; HTML : EAN, stock, sections, nutrition, image | ✅ |
| Favoris | `GET /client/mes-produits-preferes` + `GET /wishlist/ajax/category/{nXX}` (fragment crest) | ✅ |
| Fidélité | `GET /client/accueil/loyalty-infos` (crest) + `GET /fidelite/accueil` | ✅ |
| Images | CDN public `https://cdn.auchan.fr/media/<id>/B2CD/` (`?width=…&format=jpg|rw`) ; une seule photo par produit | ✅ |
| Prochain créneau | `GET /fragment/slot?displayMode=JOURNEY_BUTTON` (« Dès … ») | 🔍 vu en capture, pas encore codé |
| Liste des créneaux | `GET /slot/days/21?orderUuid&consignmentId` : exige un **brouillon de commande** | ⚠ effet de bord |
| Anti-bot | DataDome sur tout le site (`x-datadome: protected` partout) ; aucun blocage observé à faible volume, depuis l'IP de la maison | ✅ |

**Connexion humaine indispensable une fois** : la page de login Keycloak a un reCAPTCHA (et
parfois un code par e-mail). Deux voies : `auchan import-chrome` (reprend les cookies Keycloak du
Chrome habituel) ou `auchan login` (Chrome dédié piloté par Playwright).

## Architecture

```
auchan_drive/
  config.py        chemins (state/, captures/), profils, délais (0,8–1,5 s), ApiSettings (variables AUCHAN_API_*)
  domain/          pur Python, sans I/O : models.py, errors.py, limits.py (12 par ligne, 99 avec force,
                   montant max), sync.py (plan_sync, normalisation des libellés)
  auchan/          adaptateur du site : transport.py (HttpTransport | BrowserTransport, rythme, DataDome,
                   en-têtes crest), session.py, catalog.py, cart.py, account.py, client.py (façade)
    parsing/       un module par page : search, product, favorites, loyalty, cart (JSON), slot, store, images
  services/        cas d'usage partagés CLI/API : cart.py (quantités, synchro), mapping.py (candidats)
  storage/         SQLite state/<profil>.db (WAL, 0600) : db.py, jobs.py, mappings.py, state.py
  worker.py        AuchanGateway : seul client, seul verrou, un thread worker, états ok/waiting_human/blocked
  api/             FastAPI : app.py (create_app), auth.py, cache.py, errors.py, schemas.py,
                   server.py (enveloppe ASGI + journaux sans données), routers/ (13 routes /v1)
  cli/             main.py (argparse, codes de sortie) ; commands/ : session, catalog, cart, account,
                   tools (login, import-chrome, capture, routes, unblock), serve
  desktop/         Mac seulement (extra `desktop`) : browser.py (Playwright : login, capture, secrets
                   masqués), chrome_import.py (cookies Keycloak du Chrome macOS), routes.py (captures → Markdown)
tests/             unit/ et api/ (pytest, respx, TestClient) ; fixtures/ anonymisées (voir son README)
scripts/           anonymize.py, capture_fixtures.py
docs/API.md        routes du site (§1-9) et API locale (§10)
state/             <profil>.storage.json (cookies, 0600), <profil>.browser.json (UA), <profil>.db, <profil>.lock, <profil>.chrome-profile/
captures/          captures réseau JSONL (données perso, 0600)
```

Règles de dépendance : `domain` ne dépend de rien ; `auchan` → `domain` ; `services` → `domain` et des
protocoles ; `api` et `cli` → `services` ; `desktop` importé à la demande par la CLI seulement.

**Compte de développement** : profil `dev`, compte poubelle (sans commande, donc sans favori ni carte de
fidélité), usage libre sauf règles 1, 4 et 5. **Tout essai sur le site passe par `--profile dev`**, jamais
`default`. Laisser son panier vide après usage.

Profils : `default` (compte réel, session propre au POC, indépendante du Chrome de l'utilisateur)
et `anon` (tests sans compte, drive de test Tolbiac, seller `335887d0-…`, magasin 6197).

## Commandes

```bash
uv sync
uv run --extra desktop auchan import-chrome   # ou : login | capture | --transport browser (extra desktop obligatoire)
uv run auchan status | refresh | cart [--json|--raw]
uv run auchan search "lait" [--json]   | product C1815434 [--json] [--images DIR --width 800]
uv run auchan favorites [--json]       | loyalty [--json] [--quick] | slots [--json]
uv run auchan set <productId> <offerId> <qté>   # 0 = retirer ; > 12 exige --force, > 99 refusé
uv run auchan smoke [--query "pâtes"]  # test de bout en bout, panier inchangé à la fin
uv run --extra desktop auchan capture  # Chrome dédié connecté, enregistre les routes
uv run auchan routes captures/*.jsonl --out <fichier hors dépôt>
AUCHAN_API_TOKENS=<jeton ≥ 32 car.> uv run auchan --profile dev serve [--host 127.0.0.1] [--port 8765] [--allow-lan]
uv run auchan --profile dev unblock    # lève le blocage DataDome de l'API (puis relancer serve) ; sans base : code 1
uv run pytest -q && uv run ruff check .
# options globales : --profile <nom>  --transport http|browser  -v
```

`serve` : réglages de `ApiSettings.from_env()` (`AUCHAN_API_TOKENS`, `AUCHAN_API_PROFILE`,
`AUCHAN_MAX_CART_CENTS`) ; profil : `--profile` > `AUCHAN_API_PROFILE` > `default` (les autres commandes
ignorent la variable, sauf `unblock` qui suit la même règle) ; refus de toute adresse non locale sans `--allow-lan` ;
un seul worker ; journal d'accès maison (méthode, gabarit de route, statut ; ni chemin brut ni chaîne de requête) et aucune
trace d'exception dans les journaux (`api/server.py`). Essai réel : lancer le serveur en tâche de fond,
jeton dans une variable du seul processus, jamais dans un fichier versionné ; l'arrêter à la fin.

Codes de sortie : 0 ok, 1 erreur, 2 humain nécessaire (connexion), 3 blocage DataDome.

## Pièges connus de l'environnement

- `cat` est un alias cassé dans le shell : utiliser `/bin/cat` (un heredoc `cat > f` n'écrit RIEN). `ls`
  est `eza` (sa sortie est vide dans un tube : `/bin/ls`).
- `uv run` sans `--extra desktop` **désinstalle** Playwright et cryptography : toujours
  `uv run --extra desktop auchan login|import-chrome|capture` (sinon message d'erreur explicite, code 1).
- Ne jamais lancer `login`, `import-chrome` ni `capture` dans un test sans remplacer les vrais outils :
  le trousseau peut être déjà autorisé et Chrome s'ouvrir (cookies du vrai compte copiés).
- Le bac à sable de Claude ne peut pas lire `~/Library/Application Support/Google/Chrome` :
  `auchan import-chrome` doit être lancé **par l'utilisateur dans son Terminal** (macOS demande
  l'accès au trousseau, c'est lui qui clique).
- `login` et `capture` sont longs et interactifs : les lancer dans un onglet Terminal
  (`run_in_terminal`), pas avec `!` (ils seraient coupés).
- Le MCP Playwright écrit un dossier `.playwright-mcp/` dans le répertoire courant : à supprimer après usage.
- Chrome ≥ 136 refuse l'automatisation du profil par défaut : on n'utilise jamais le Chrome
  personnel de l'utilisateur, seulement un profil dédié (`state/<profil>.chrome-profile`).
- Les fragments HTML exigent `Accept: application/crest` + `X-Crest-Renderer: <x>-renderer`, sinon 404.
- Un hook bloque `cat/head/tail/sed/awk/grep/rg` sur les sources en Bash : Read, Serena, ou un petit
  script Python.
- CLI et `serve` sur le même profil : chaque envoi vers Auchan prend le verrou `state/<profil>.lock`
  (`fcntl.flock`, 0600), qui garde aussi l'heure du dernier envoi : jamais deux requêtes en même temps,
  et le délai de 0,8 à 1,5 s vaut pour tous les processus. La CLI réécrit `state/<profil>.storage.json` :
  le serveur le relit (« fichier de cookies modifié par un autre processus »). Si `state/<profil>.db`
  est `blocked` (DataDome), les commandes réseau de la CLI refusent de partir (code 3) ; seules
  `unblock`, `login`, `import-chrome`, `routes` et `serve` restent permises.

## Ce qui reste à faire (par priorité)

1. **Intégration Home Assistant** (prochaine étape) : liste de courses → `POST /v1/cart/sync` ;
   capteurs (cagnotte, prochain créneau, santé de la session via `/v1/health`) ; notifications
   actionnables pour `needs_choice` et quand une connexion humaine est nécessaire. Puis un serveur MCP
   limité à la lecture et au panier.
2. **Favoris synthétiques** : vérifier `tests/fixtures/favorites_page.html` et `favorites_fragment.html`
   contre le HTML réel d'un compte qui a des favoris (le vrai compte, en **lecture seule**). Même chose
   pour les fixtures fidélité « avec carte ».
3. **Durée de vie de la session** : relancer `uv run auchan refresh` à J+1 et J+7, puis noter
   la durée réelle de la session Keycloak « Se souvenir de moi ».
4. **Vérifier sur le téléphone** qu'un produit ajouté en HTTP apparaît dans l'app Auchan. Penser
   à l'ajouter **puis à le retirer**.
5. **Historique des commandes** : capturer `/client/mes-commandes` (pas encore visité) pour
   apprendre « intention → produit » (ex. « lait » → la référence habituelle).
6. **Créneaux** : `slots` et `GET /v1/slots/next` lisent le prochain créneau. La liste complète passe
   par un brouillon de commande : uniquement en action explicite.
7. **Tests** : un `smoke` quotidien qui alimente un `binary_sensor` HA.
8. **Plus tard, déploiement** sur Boxyz (géré par le MCP Clixz) : catégorie `automation`, à
   côté de Home Assistant. Le serveur est à domicile, donc avec une IP résidentielle, ce qui
   compte face à DataDome. Le client HTTP pur s'adapte bien au compose durci
   (`cap_drop: ALL`, non root ; `uv sync` sans l'extra `desktop`). Chromium, utile en secours, se
   marie mal avec ce durcissement. `serve --host 0.0.0.0 --allow-lan` dans le conteneur.
   L'utilisateur veut d'abord tout faire tourner **en local sur son Mac**.
9. Décider si l'on utilise `api.auchan.fr` (checkout, coupons, substitutions) : voir la règle 6.

Fait : couche API (ancienne étape 6) — lectures avec cache, écritures en tâches 202 avec
`Idempotency-Key`, `POST /cart/sync` et table de correspondances, file SQLite et un seul worker,
états `waiting_human` / `blocked`, plafonds de quantité et de montant, aucune route de commande.
Revue finale (27/11/2026) : verrou de profil entre processus, CLI refusée si `blocked`, aucun corps
d'Auchan dans les messages, tâches et journaux, arrêt propre (tâche remise en file), au plus 10
recherches de candidats par synchro, lectures `busy` après 2 s d'attente du verrou.
Fusion dans `main` et push (27/11/2026). Session du vrai compte réimportée dans `default` (30/11/2026).

## Historique

- Conversation d'origine : `0142345e-cd38-4e69-b194-53667fc11ebf` (24/11/2026).
- Commits : `519b47f` (commit initial de GitHub), `f0f3b4e` (POC HTTP pur + plan B navigateur).
- Conception et plan de la réorganisation + API (26/11/2026) : hors dépôt, dans
  `~/Documents/Claude/plans/auchan-drive/`. Travail sur la branche `feat/api` (16 tâches + revue finale,
  dont la commande `serve` et l'essai réel du 27/11/2026), fusionnée dans `main` (`6bfa989`) et poussée.

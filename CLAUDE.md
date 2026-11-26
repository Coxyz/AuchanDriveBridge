# AuchanDriveBridge — contexte pour Claude

API personnelle **non officielle** au-dessus d'Auchan Drive (auchan.fr), pour faire ses courses
par programme depuis Home Assistant. Statut : **preuve de faisabilité (POC) validée** sur un vrai
compte, le 24/11/2026.

- Dépôt : `git@github.com:Coxyz/AuchanDriveBridge.git` (**privé**), branche `main`.
- Dossier local : `/Users/alexandre/Documents/Dev/HomeAssistant/auchan-drive`.
- Langue : **tout en français** (réponses, commentaires, docs, messages de commit).
- Détail des routes de l'API interne : [docs/API.md](docs/API.md). Usage : [README.md](README.md).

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
  cli.py           CLI `auchan` (argparse)
  client.py        métier : session, drive, recherche, panier, produit, favoris, fidélité
  transport.py     HttpTransport (httpx + cookies state/) | BrowserTransport (fetch() dans Chrome)
                   rythme humain, détection DataDome, en-têtes « crest » des fragments
  domain/          modèles, erreurs, plafonds (pur, sans I/O)
  parsing_json.py  parsing JSON strict (SchemaChanged si un champ disparaît), provisoire
  parsing.py       parsing HTML : vignettes, fiche produit, favoris, fidélité, URL d'images
  browser.py       Playwright : login manuel, connexion par cookies Keycloak, capture réseau
                   (secrets masqués : JWT, *token*, *apiKey*, password)
  chrome_import.py import des SEULS cookies Keycloak du Chrome macOS (trousseau « Chrome Safe Storage »)
  routes.py        captures JSONL → catalogue de routes en Markdown
  config.py        chemins (state/, captures/), profils, délais, plafond de quantité (12)
docs/API.md        catalogue des routes (§1-6 anonyme, §7 connecté, §8 capture, §9 produit/favoris/fidélité)
state/             <profil>.storage.json (cookies, 0600), <profil>.browser.json (UA), <profil>.chrome-profile/
captures/          captures réseau JSONL (données perso, 0600)
```

**Compte de développement** : profil `dev`, compte poubelle, usage libre sauf règles 1, 4 et 5.

Profils : `default` (compte réel, session propre au POC, indépendante du Chrome de l'utilisateur)
et `anon` (tests sans compte, drive de test Tolbiac, seller `335887d0-…`, magasin 6197).

## Commandes

```bash
uv sync --all-extras                   # `login`, `import-chrome` et `capture` exigent l'extra desktop (`--extra desktop`)
uv run auchan import-chrome            # ou : uv run auchan login
uv run auchan status | refresh | cart [--json|--raw]
uv run auchan search "lait" [--json]   | product C1815434 [--json] [--images DIR --width 800]
uv run auchan favorites [--json]       | loyalty [--json] [--quick]
uv run auchan set <productId> <offerId> <qté>   # 0 = retirer ; > 12 exige --force
uv run auchan smoke [--query "pâtes"]  # test de bout en bout, panier inchangé à la fin
uv run auchan capture                  # Chrome dédié connecté, enregistre les routes
uv run auchan routes captures/*.jsonl --out <fichier hors dépôt>
# options globales : --profile <nom>  --transport http|browser  -v
```

Codes de sortie : 0 ok, 1 erreur, 2 humain nécessaire (connexion), 3 blocage DataDome.

## Pièges connus de l'environnement

- `cat` est un alias cassé dans le shell : utiliser `/bin/cat`. `ls` est `eza`.
- Le bac à sable de Claude ne peut pas lire `~/Library/Application Support/Google/Chrome` :
  `auchan import-chrome` doit être lancé **par l'utilisateur dans son Terminal** (macOS demande
  l'accès au trousseau, c'est lui qui clique).
- `login` et `capture` sont longs et interactifs : les lancer dans un onglet Terminal
  (`run_in_terminal`), pas avec `!` (ils seraient coupés).
- Le MCP Playwright écrit un dossier `.playwright-mcp/` dans le répertoire courant : à supprimer après usage.
- Chrome ≥ 136 refuse l'automatisation du profil par défaut : on n'utilise jamais le Chrome
  personnel de l'utilisateur, seulement un profil dédié (`state/<profil>.chrome-profile`).
- Les fragments HTML exigent `Accept: application/crest` + `X-Crest-Renderer: <x>-renderer`, sinon 404.

## Ce qui reste à faire (par priorité)

1. **Commiter et pousser** le travail en cours, s'il ne l'est pas encore (`git status`) :
   `import-chrome`, session indépendante, favoris, fidélité, fiche produit et images, correctifs
   de capture, ce `CLAUDE.md`.
2. **Durée de vie de la session** : relancer `uv run auchan refresh` à J+1 et J+7, puis noter
   la durée réelle de la session Keycloak « Se souvenir de moi ».
3. **Vérifier sur le téléphone** qu'un produit ajouté en HTTP apparaît dans l'app Auchan. Penser
   à l'ajouter **puis à le retirer**.
4. **Historique des commandes** : capturer `/client/mes-commandes` (pas encore visité) pour
   apprendre « intention → produit » (ex. « lait » → la référence habituelle).
5. **Créneaux** : commande `slots` en lecture seule à partir de `/fragment/slot` (prochain
   créneau). La liste complète passe par un brouillon de commande : uniquement en action explicite.
6. **Couche API** (FastAPI), d'après le pré-mortem :
   - lectures synchrones avec cache : `GET /health`, `/products/search`, `/cart`, `/favorites`, `/loyalty`, `/slots/next` ;
   - écritures asynchrones (réponse 202) : `PUT /cart/items/{id}` avec `Idempotency-Key`, et
     `POST /cart/sync` (liste HA → panier) ;
   - un seul worker et une file d'attente SQLite ; relire le panier avant toute écriture ;
   - états `WAITING_HUMAN` / `NEEDS_CHOICE`, plafonds de quantité et de montant ;
   - **aucune** route de validation de commande. Jeton Bearer par client.
7. **Home Assistant** : liste de courses → `/cart/sync` ; capteurs (cagnotte, prochain
   créneau, santé de la session) ; notifications actionnables si une connexion humaine est
   nécessaire. Puis un serveur MCP limité à la lecture et au panier.
8. **Tests** : pytest sur des pages HTML et JSON anonymisées (fixtures sans données perso),
   plus un `smoke` quotidien qui alimente un `binary_sensor` HA.
9. **Plus tard, déploiement** sur Boxyz (géré par le MCP Clixz) : catégorie `automation`, à
   côté de Home Assistant. Le serveur est à domicile, donc avec une IP résidentielle, ce qui
   compte face à DataDome. Le client HTTP pur s'adapte bien au compose durci
   (`cap_drop: ALL`, non root). Chromium, utile en secours, se marie mal avec ce durcissement.
   L'utilisateur veut d'abord tout faire tourner **en local sur son Mac**.
10. Décider si l'on utilise `api.auchan.fr` (checkout, coupons, substitutions) : voir la règle 6.

## Historique

- Conversation d'origine : `0142345e-cd38-4e69-b194-53667fc11ebf` (24/11/2026).
- Commits : `519b47f` (commit initial de GitHub), `f0f3b4e` (POC HTTP pur + plan B navigateur).

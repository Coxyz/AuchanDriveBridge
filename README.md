# AuchanDriveBridge

API personnelle non officielle pour Auchan Drive : recherche, panier et créneaux en HTTP pur,
après une connexion manuelle unique dans Chrome. Pensée pour Home Assistant.

> **Statut : preuve de faisabilité (POC), avec une API locale.** Projet personnel, **non affilié à Auchan**.

Piloter **son propre** compte Auchan Drive par programme, sans API officielle.

**Principe.** Un humain se connecte **une fois** dans un vrai Chrome : reCAPTCHA, code par
e-mail, « Se souvenir de moi ». Ensuite, tout passe par les endpoints JSON internes du site,
**en HTTP pur** (sans navigateur). Le navigateur reste en plan B, si DataDome refuse.

> Usage personnel, faible volume, rythme humain (0,8 à 1,5 s entre deux requêtes, une seule à la fois).
> Les CGU d'Auchan interdisent l'extraction automatisée à des fins commerciales ou pour
> entraîner une IA. Le risque concret, c'est un blocage du compte : ne force jamais un
> challenge DataDome. **Le POC ne paie pas et ne valide aucune commande.**

## Installation

```bash
git clone git@github.com:Coxyz/AuchanDriveBridge.git
cd AuchanDriveBridge
uv sync                 # CLI HTTP et API (Mac, serveur, Raspberry Pi)
```

L'extra `desktop` (Playwright, cryptography) n'est utile qu'à `login`, `import-chrome`, `capture`
et `--transport browser`. **Passe `--extra desktop` à chaque `uv run` de ces commandes**
(`uv run --extra desktop auchan import-chrome`) : `uv run` remet l'environnement à l'état par défaut
à chaque appel et retire donc l'extra installé par un `uv sync --all-extras` précédent. Sans l'extra,
ces commandes s'arrêtent avec un message qui donne la bonne commande. Ces commandes utilisent le **Google Chrome installé** (`channel="chrome"`),
donc aucun navigateur à télécharger. À défaut : `uv run playwright install chromium`.

## Protocole de test (preuve de faisabilité)

| Étape | Commande | Ce qu'on vérifie |
|---|---|---|
| 1. Connexion | `uv run --extra desktop auchan import-chrome` **ou** `uv run --extra desktop auchan login` | Soit tu réutilises la session de ton Chrome habituel (voir plus bas), soit un Chrome dédié s'ouvre pour te connecter (coche « Se souvenir de moi ») et choisir ton drive. La session est exportée dans `state/`. |
| 2. État | `uv run auchan status` | Connecté ? Quel drive ? Le panier est-il lisible **en HTTP pur** ? |
| 3. Recherche | `uv run auchan search "lait demi-écrémé"` | Prix, `productId`, `offerId` et stock du drive |
| 4. Bout en bout | `uv run auchan smoke` | Recherche, ajout ×1, relecture puis retrait. Seul un produit absent du panier est touché. |
| 5. Téléphone | ajoute un produit avec `set`, regarde l'app | Le panier rempli en HTTP apparaît-il dans l'app Auchan ? |
| 6. Plan B | `uv run --extra desktop auchan --transport browser smoke` | Les mêmes requêtes, exécutées dans Chrome |
| 7. Durée de session | `uv run auchan refresh` (à J+1, J+7…) | Le **SSO silencieux** renouvelle-t-il la session sans mot de passe ni navigateur ? |
| 8. Découverte | `uv run --extra desktop auchan capture` | Enregistre toutes les routes pendant que tu navigues : créneaux, commandes, favoris, fidélité. |
| 9. Catalogue | `uv run auchan routes captures/*.jsonl --out docs/routes-capturees.md` | Résume les captures en tableau de routes |

### Réutiliser ta session Chrome (macOS)

Déjà connecté à auchan.fr dans ton Chrome habituel ? Inutile de te reconnecter :

```bash
uv run --extra desktop auchan import-chrome --dry-run   # montre le profil et les cookies concernés, sans rien lire de secret
uv run --extra desktop auchan import-chrome             # macOS demande l'accès à « Chrome Safe Storage » : Autoriser
uv run auchan status
```

- La commande lit **uniquement** les cookies Keycloak de `compte.auchan.fr` (la session « Se
  souvenir de moi »). Elle les déchiffre avec la clé du trousseau et les écrit dans `state/` en
  `0600`. Le POC se crée ensuite **sa propre** session www par le SSO silencieux.
- La session www de ton Chrome (`connect.sid`) n'est ni copiée ni remplacée, pas plus que le
  cookie `datadome`, lié à l'empreinte de ton Chrome.
- `cart`, `set` et `smoke` renouvellent seuls la session expirée (SSO silencieux), au lieu de
  continuer en anonyme sur un autre panier.
- Le Chrome dédié (`--transport browser`, `capture`) se connecte avec ces mêmes cookies
  Keycloak, sans mot de passe.
- Si plusieurs profils Chrome sont connectés, le plus récent est pris par défaut :
  `--chrome-profile "Nom"` pour choisir.
- Sans cookie `KEYCLOAK_REMEMBER_ME`, la session ne se renouvellera probablement pas seule.
  Reconnecte-toi alors dans Chrome en cochant « Se souvenir de moi », puis relance l'import.
- On ne pilote pas directement ton Chrome : son profil est verrouillé tant qu'il tourne, et
  depuis Chrome 136 l'automatisation est refusée sur le profil par défaut.
- À lancer depuis le Terminal. Si macOS refuse l'accès au dossier de Chrome, donne au Terminal
  l'« Accès complet au disque ».

### Lecture du compte et du catalogue (aucun effet de bord)

| Commande | Ce qu'elle renvoie | Requêtes |
|---|---|---|
| `uv run auchan product C1815434` | Fiche complète : prix, prix au kg ou au L, stock du drive, EAN, rayons, note, description, ingrédients, origine, conservation, contact, tableau nutritionnel, images | 1 |
| `uv run auchan product C1815434 --images ./img --width 800` | La même fiche, plus les images téléchargées (JPEG ; sans `--width` : taille d'origine) | 1 + images |
| `uv run auchan favorites` | « Mes produits préférés » par rayon : prix, disponibilité, référence, image | 1 + 1 par rayon |
| `uv run auchan loyalty` | Cagnotte Waaoh!, échéance, bons à activer, défis (`--quick` : cagnotte seule) | 2 (1 avec `--quick`) |
| `uv run auchan slots` | Prochain créneau de retrait (« Dès … »), en lecture seule | 1 |
| `uv run auchan search "beurre" --json` | Résultats complets, avec l'URL de l'image | 1 |
| `uv run auchan cart --json` / `--raw` | Panier simplifié / réponse brute d'Auchan (EAN, références, labels, rayons…) | 2 à 3 |

`product` accepte une référence (`C…`), un chemin (`/…/pr-C…`) ou une URL. Toutes ces commandes
acceptent `--json`. Images : `https://cdn.auchan.fr/media/<id>/B2CD/` donne l'original ; ajoute
`?width=800&height=800&fit=pad&format=jpg` (ou `format=rw` pour du WebP) pour une version
redimensionnée. Le CDN est public : pas besoin de cookies.

Autres commandes : `set <productId> <offerId> <qté>` (0 = retirer ; au-delà de 12, `--force`, jamais
plus de 99), `set-store` (anonyme), `serve` (l'API, ci-dessous), `unblock` (lève le blocage DataDome
de l'API), `-v` pour voir chaque requête, `--profile <nom>` pour isoler une session.

Codes de sortie : `0` ok, `1` erreur, `2` action humaine nécessaire (connexion), `3` blocage DataDome.

La CLI et `serve` peuvent tourner en même temps sur un profil : chaque requête vers Auchan prend le
verrou `state/<profil>.lock` (`0600`), qui garde l'heure du dernier envoi. Jamais deux requêtes à la
fois, et le délai de 0,8 à 1,5 s vaut pour tous les processus du profil. Si l'API a enregistré un
blocage DataDome (`state/<profil>.db` en `blocked`), les commandes qui appellent Auchan refusent de
partir (code `3`, aucune requête) ; `unblock`, `login`, `import-chrome`, `routes` et `serve` restent
permises.

## API locale (`auchan serve`)

Une API HTTP (FastAPI) au-dessus de la même logique que la CLI, pour Home Assistant ou un script.

```bash
T=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')   # un jeton, gardé dans ce shell
export AUCHAN_API_TOKENS=$T
uv run auchan --profile dev serve              # http://127.0.0.1:8765, doc interactive sur /docs
uv run auchan serve --port 9000                # autre port
uv run auchan serve --host 0.0.0.0 --allow-lan # toutes les interfaces : refusé sans --allow-lan
```

- **Écoute locale uniquement** (`127.0.0.1`, `localhost` ou `::1`) ; toute autre adresse exige
  `--allow-lan`. Un seul processus, un seul worker : jamais deux requêtes vers Auchan en même temps
(et le verrou du profil vaut aussi pour la CLI lancée à côté). Pendant une longue synchro, une
lecture attend au plus 2 s, puis sert le cache périmé ou répond `503 busy`.
- Profil : l'option globale `--profile`, sinon `AUCHAN_API_PROFILE`, sinon `default`.
- Lancé à la main dans un Terminal (Ctrl-C pour arrêter). Les tâches et les correspondances sont
  gardées dans `state/<profil>.db` (SQLite, `0600`).

| Variable | Rôle | Défaut |
|---|---|---|
| `AUCHAN_API_TOKENS` | **Obligatoire.** Jetons Bearer acceptés, séparés par des virgules, 32 caractères au moins chacun (un par client) | — |
| `AUCHAN_API_PROFILE` | Profil Auchan, si `--profile` n'est pas donné | `default` |
| `AUCHAN_MAX_CART_CENTS` | Montant maximal du panier après une synchro, en centimes | `30000` (300 €) |
| `AUCHAN_MIN_DELAY` / `AUCHAN_MAX_DELAY` | Délai aléatoire entre deux requêtes vers Auchan, en secondes | `0.8` / `1.5` |
| `AUCHAN_STATE_DIR` | Dossier des cookies et de la base | `state/` |

**Journaux.** Une ligne par requête : méthode, gabarit de route, statut (`PUT /v1/mappings/{label} 200`,
`<inconnue>` pour une route qui n'existe pas). Jamais le chemin brut (libellés, références), la chaîne
de requête (termes de recherche), l'adresse du client, le jeton ni le contenu d'une réponse. Une
erreur interne n'écrit que le type de l'exception et le gabarit de route, sans trace.

### Routes

Toutes sous `/v1` ; toutes exigent `Authorization: Bearer <jeton>` sauf `GET /v1/health`.
Montants en centimes. Les lectures passent par un cache mémoire et portent `stale` et `cached_at`.

Exemple complet, à coller tel quel dans un shell (`curl` et `python3` requis). **Il modifie le
panier** : essaie-le sur le profil `dev`, panier vide. À la fin, il retire les produits qu'il a
touchés (quantité 0, même s'ils étaient déjà au panier) et la correspondance `lait`.

```bash
T=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
B=http://127.0.0.1:8765/v1; H="Authorization: Bearer $T"
AUCHAN_API_TOKENS=$T uv run auchan --profile dev serve &      # serveur en tâche de fond
until curl -s -o /dev/null $B/health; do sleep 1; done
json() { python3 -c "import sys,json;d=json.load(sys.stdin);print($1)"; }
wait_job() {  # interroge la tâche jusqu'à un état terminal, puis l'affiche
  while :; do R=$(curl -s -H "$H" "$B/jobs/$1"); S=$(echo "$R" | json 'd["status"]')
    case $S in queued|running) sleep 1 ;; *) echo "$R"; return ;; esac; done; }

curl -s $B/health; echo                            # {"state":"ok",…} : public, aucun appel à Auchan
curl -s "$B/health?check=1"; echo                  # vérifie la session chez Auchan (au plus 1 fois par minute)
curl -s -o /dev/null -w '%{http_code}\n' $B/cart   # 401 : jeton exigé
curl -s -H "$H" "$B/products/search?q=lait" > /tmp/recherche.json            # recherche (cache 10 min)
PID=$(json 'd["products"][0]["product_id"]' < /tmp/recherche.json)
OID=$(json 'd["products"][0]["offer_id"]' < /tmp/recherche.json)
REF=$(json 'd["products"][0]["reference"]' < /tmp/recherche.json)
curl -s -H "$H" $B/products/$REF | json 'd["name"], d["price_cents"]'       # fiche produit (cache 1 h)
curl -s -H "$H" $B/cart; echo                      # panier (cache 1 min, vidé après chaque écriture)
curl -s -H "$H" $B/favorites; echo                 # produits préférés (cache 1 h)
curl -s -H "$H" $B/loyalty; echo                   # fidélité (cache 1 h)
curl -s -H "$H" $B/slots/next; echo                # prochain créneau, lecture seule (cache 15 min)

# Écriture : 202 + tâche à suivre (en-tête Location: /v1/jobs/<id>) ; quantité cible, 0 = retirer
JOB=$(curl -s -X PUT -H "$H" -H 'Content-Type: application/json' -H "Idempotency-Key: essai-$RANDOM" \
  -d "{\"offer_id\":\"$OID\",\"quantity\":1}" $B/cart/items/$PID | json 'd["job_id"]')
wait_job $JOB                                      # … "status":"done" …

# Synchro d'une liste : libellé inconnu → needs_choice + candidats
JOB=$(curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  -d '{"items":[{"label":"lait"}]}' $B/cart/sync | json 'd["job_id"]')
wait_job $JOB > /tmp/synchro.json; json 'd["status"]' < /tmp/synchro.json   # needs_choice
# Choix : un candidat recopié tel quel, plus default_qty (base locale, aucun appel à Auchan)
json 'json.dumps(dict(d["result"]["items"][0]["candidates"][0], default_qty=1))' < /tmp/synchro.json \
  | curl -s -X PUT -H "$H" -H 'Content-Type: application/json' -d @- $B/mappings/lait; echo
curl -s -H "$H" $B/mappings; echo
JOB=$(curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  -d '{"items":[{"label":"Lait"}]}' $B/cart/sync | json 'd["job_id"]')
wait_job $JOB                                      # updated, ou unchanged si ce lait est celui déjà ajouté

# Remise en état (seulement les deux produits touchés ici), puis arrêt du serveur
for P in "$PID,$OID" $(json '(lambda c: c["product_id"]+","+c["offer_id"])(d["result"]["items"][0]["candidates"][0])' < /tmp/synchro.json); do
  JOB=$(curl -s -X PUT -H "$H" -H 'Content-Type: application/json' \
    -d "{\"offer_id\":\"${P#*,}\",\"quantity\":0}" $B/cart/items/${P%,*} | json 'd["job_id"]')
  wait_job $JOB > /dev/null
done
curl -s -o /dev/null -w '%{http_code}\n' -X DELETE -H "$H" $B/mappings/lait   # 204, puis 404 si rejoué
kill %1
```

**Synchroniser une liste** (`POST /cart/sync`) : chaque libellé est normalisé (minuscules, sans
accents ni espaces superflus : « Pâtes » → `pates`) puis cherché dans la table de correspondances.
La synchro **ne baisse jamais une quantité et ne retire jamais une ligne** ; elle monte seulement
jusqu'à la quantité voulue (`quantity`, sinon `default_qty` de la correspondance). Chaque article
du résultat a un statut :

| Statut | Sens |
|---|---|
| `updated` | quantité montée (`before` → `after`) |
| `unchanged` | déjà au moins à la quantité voulue |
| `needs_choice` | libellé inconnu : 3 à 5 `candidates` (favoris d'abord, puis recherche) ; au-delà de 10 articles à chercher dans une synchro, `candidates: []` et `reason: "candidats_non_cherches"` (relance la synchro après avoir choisi les premiers) ; une recherche en échec donne aussi `candidates: []` |
| `refused` | plafond par ligne, montant maximal du panier ou prix inconnu (`reason`) |
| `unavailable` | Auchan refuse le produit (rupture, offre changée) : correspondance marquée `stale` |

Pour un libellé inconnu, recopie tel quel un des `candidates` dans `PUT /mappings/{libellé}` en
ajoutant `default_qty` : la synchro suivante l'utilise. Une tâche dont un article reste à choisir se
termine en `needs_choice`.

**Suivre une tâche.** Interroge `GET /v1/jobs/{id}` toutes les secondes environ jusqu'à un état final :
`done`, `needs_choice`, `failed` ou `blocked` (DataDome, voir plus bas). Avant, elle est `queued` ou
`running`. Session expirée : c'est la **passerelle** qui passe en `waiting_human` (`GET /v1/health`),
la tâche, elle, reste `queued` ; refais `import-chrome`, elle repart dès que le serveur relit une
session valide (tâche suivante ou `GET /v1/health?check=1`). Une tâche interrompue par un arrêt ou un
redémarrage du serveur repart d'elle-même, sans doublon (quantités cibles, panier relu) et sans
consommer d'essai.

**Idempotence.** En-tête `Idempotency-Key` facultatif sur `PUT /cart/items` et `POST /cart/sync` :
même clé et même corps → la même tâche (202) ; même clé, autre corps → `409`. Clés et tâches
terminées gardées 7 jours.

**Erreurs.** Toujours un corps `{"error": "<code>", "detail": "<texte>"}` :

| HTTP | `error` | Quand |
|---|---|---|
| 401 | `unauthorized` | jeton absent ou faux |
| 404 | `not_found` | route, tâche, correspondance ou produit inconnu |
| 409 | `idempotency_conflict` | `Idempotency-Key` déjà utilisée avec un autre corps |
| 422 | `invalid` / `limit_exceeded` | `invalid` : entrée invalide ; `limit_exceeded` : plus de 12 par ligne sans `force`, ou plus de 99 même avec `force` |
| 502 | `upstream` | Auchan a répondu une erreur ou une page inattendue |
| 503 | `waiting_human` / `blocked` / `network` / `busy` | session expirée, blocage DataDome, Auchan injoignable, ou passerelle occupée plus de 2 s par une tâche (`busy`, `Retry-After: 5`) ; toujours avec `Retry-After`. Les lectures servent alors le cache s'il existe (`stale: true`) |
| 500 | `internal` | erreur interne (journalisée sans trace) |

**Blocage DataDome.** Un 403 DataDome passe la passerelle en `blocked`, enregistré dans la base :
plus aucune requête vers Auchan, même après un redémarrage. Résous le challenge à la main dans
Chrome, puis `uv run auchan --profile <nom> unblock` et relance `serve`. Sans `--profile`, `unblock`
suit la même règle que `serve` (`AUCHAN_API_PROFILE`, sinon `default`) ; s'il n'y a pas de base pour
ce profil, il le dit et sort en code `1` sans en créer.

**Aucune route ne commande, ne paie, ne réserve de créneau ni n'entre dans le checkout.** Il n'en
existe pas, et un test vérifie qu'aucune n'apparaît ni dans l'application ni dans `/openapi.json`.

## Comment ça marche

```
cli/ (auchan) ─┐                      ┌─ api/ (FastAPI) ── worker.py (un thread, file SQLite)
               └──► services/ ◄───────┘
                   (panier, synchro, correspondances)
                        │
                        ▼
domain/ (modèles, plafonds, plan de synchro : pur)     storage/ (SQLite : tâches, correspondances, état)
                        │
                        ▼
auchan/ (client du site : session, catalogue, panier, compte ; parsing/ par page)
  transport.py ├─ HttpTransport    : httpx + cookies exportés (state/<profil>.storage.json)
               └─ BrowserTransport : fetch() dans le vrai Chrome du profil (plan B)
desktop/ (Mac) : login, capture réseau, import des cookies Chrome, captures → catalogue
```

Points clés, observés sur le site (voir `docs/API.md`) :
- **Choix du drive** : `POST /journey/update` (formulaire). Sans drive, ni prix ni stock.
- **Panier** : `GET /cart`, puis `POST /cart/update` avec une **quantité cible** (idempotent),
  plusieurs articles par requête. Pour modifier ou retirer une ligne, il faut **l'`id` de la
  ligne**, sinon erreur 500. Le panier est toujours relu avant chaque écriture : le site fait foi.
- **Quantité réelle ≠ demandée** si le stock manque : le client compare les deux.
- **Session** : `connect.sid` dure 24 h. `GET /auth/silent-check-sso` rejoue l'OIDC
  `prompt=none` avec les cookies Keycloak (« Se souvenir de moi »), sans captcha.
- **DataDome** : `x-datadome: protected` est présent partout. Seul un 403 ou 429 avec un lien
  captcha est un blocage : le POC s'arrête alors et demande un humain.

## Catalogue des routes

`docs/API.md` recense environ 120 routes du site trouvées en anonyme (JS du site, configs publiques,
GET de vérification) : drive, recherche, fiche produit, panier, créneaux, commandes, favoris,
fidélité. Son §10 décrit l'API locale.

À savoir :
- Les fragments HTML (`/offering-contexts`, `/slot/days/21`…) exigent les en-têtes
  `Accept: application/crest` et `X-Crest-Renderer: <x>-renderer`, sinon ils répondent 404.
- `api.auchan.fr` (passerelle Gravitee : checkout, créneaux, commandes) n'a **pas** été appelé.
  Ce sera une décision explicite. Le POC n'utilise que `www.auchan.fr`.

## Tests

```bash
uv run pytest -q          # fixtures anonymisées (tests/fixtures/), aucun appel réseau
uv run ruff check .
```

## Sécurité

- `state/` contient tes cookies de session, c'est-à-dire **l'accès à ton compte**, et la base de
  l'API. Il est créé en `0700`, avec des fichiers en `0600`, et ignoré par git. Ne le copie nulle part.
- `captures/` contient des données personnelles (commandes, adresse). Sont masqués : les
  en-têtes `Cookie`, `Authorization` et `X-Gravitee-Api-Key`, les corps de la page de
  connexion, les JWT, et les champs `*token*`, `*apiKey*`, `*secret*` et `password` (JSON,
  HTML ou formulaire).
- Aucun mot de passe n'est stocké : la connexion se fait à la main dans Chrome.
- Garde-fous : au-delà de 12 unités par ligne, il faut `--force` (`force` dans l'API), jamais plus de
  99 ; la synchro refuse ce qui dépasserait `AUCHAN_MAX_CART_CENTS`.
- Les jetons d'API ne sont jamais journalisés ; comparés à temps constant.

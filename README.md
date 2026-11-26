# AuchanDriveBridge

API personnelle non officielle pour Auchan Drive : recherche, panier et créneaux en HTTP pur,
après une connexion manuelle unique dans Chrome. Pensée pour Home Assistant.

> **Statut : preuve de faisabilité (POC).** Projet personnel, **non affilié à Auchan**.

Piloter **son propre** compte Auchan Drive par programme, sans API officielle.

**Principe.** Un humain se connecte **une fois** dans un vrai Chrome : reCAPTCHA, code par
e-mail, « Se souvenir de moi ». Ensuite, tout passe par les endpoints JSON internes du site,
**en HTTP pur** (sans navigateur). Le navigateur reste en plan B, si DataDome refuse.

> Usage personnel, faible volume, rythme humain (1,2 à 2,5 s entre deux requêtes).
> Les CGU d'Auchan interdisent l'extraction automatisée à des fins commerciales ou pour
> entraîner une IA. Le risque concret, c'est un blocage du compte : ne force jamais un
> challenge DataDome. **Le POC ne paie pas et ne valide aucune commande.**

## Installation

```bash
git clone git@github.com:Coxyz/AuchanDriveBridge.git
cd AuchanDriveBridge
uv sync
```

Le POC utilise le **Google Chrome installé** (`channel="chrome"`), donc aucun navigateur à
télécharger. À défaut : `uv run playwright install chromium`.

## Protocole de test (preuve de faisabilité)

| Étape | Commande | Ce qu'on vérifie |
|---|---|---|
| 1. Connexion | `uv run auchan import-chrome` **ou** `uv run auchan login` | Soit tu réutilises la session de ton Chrome habituel (voir plus bas), soit un Chrome dédié s'ouvre pour te connecter (coche « Se souvenir de moi ») et choisir ton drive. La session est exportée dans `state/`. |
| 2. État | `uv run auchan status` | Connecté ? Quel drive ? Le panier est-il lisible **en HTTP pur** ? |
| 3. Recherche | `uv run auchan search "lait demi-écrémé"` | Prix, `productId`, `offerId` et stock du drive |
| 4. Bout en bout | `uv run auchan smoke` | Recherche, ajout ×1, relecture puis retrait. Seul un produit absent du panier est touché. |
| 5. Téléphone | ajoute un produit avec `set`, regarde l'app | Le panier rempli en HTTP apparaît-il dans l'app Auchan ? |
| 6. Plan B | `uv run auchan --transport browser smoke` | Les mêmes requêtes, exécutées dans Chrome |
| 7. Durée de session | `uv run auchan refresh` (à J+1, J+7…) | Le **SSO silencieux** renouvelle-t-il la session sans mot de passe ni navigateur ? |
| 8. Découverte | `uv run auchan capture` | Enregistre toutes les routes pendant que tu navigues : créneaux, commandes, favoris, fidélité. |
| 9. Catalogue | `uv run auchan routes captures/*.jsonl --out docs/routes-capturees.md` | Résume les captures en tableau de routes |

### Réutiliser ta session Chrome (macOS)

Déjà connecté à auchan.fr dans ton Chrome habituel ? Inutile de te reconnecter :

```bash
uv run auchan import-chrome --dry-run   # montre le profil et les cookies concernés, sans rien lire de secret
uv run auchan import-chrome             # macOS demande l'accès à « Chrome Safe Storage » : Autoriser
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
| `uv run auchan search "beurre" --json` | Résultats complets, avec l'URL de l'image | 1 |
| `uv run auchan cart --json` / `--raw` | Panier simplifié / réponse brute d'Auchan (EAN, références, labels, rayons…) | 2 à 3 |

`product` accepte une référence (`C…`), un chemin (`/…/pr-C…`) ou une URL. Toutes ces commandes
acceptent `--json`, pratique pour Home Assistant. Images : `https://cdn.auchan.fr/media/<id>/B2CD/`
donne l'original ; ajoute `?width=800&height=800&fit=pad&format=jpg` (ou `format=rw` pour du WebP)
pour une version redimensionnée. Le CDN est public : pas besoin de cookies.

Autres commandes : `cart`, `set <productId> <offerId> <qté>`, `set-store` (anonyme),
`-v` pour voir chaque requête, `--profile <nom>` pour isoler une session.

Codes de sortie : `0` ok, `1` erreur, `2` action humaine nécessaire (connexion), `3` blocage DataDome.

## Comment ça marche

```
cli.py ──► client.py (métier : session, drive, recherche, panier)
               │
               ▼
          transport.py
           ├─ HttpTransport    : httpx + cookies exportés (state/<profil>.storage.json)
           └─ BrowserTransport : fetch() dans le vrai Chrome du profil (plan B)
browser.py : login manuel, capture réseau      routes.py : captures → catalogue
```

Points clés, observés sur le site (voir `docs/API.md`) :
- **Choix du drive** : `POST /journey/update` (formulaire). Sans drive, ni prix ni stock.
- **Panier** : `GET /cart`, puis `POST /cart/update` avec une **quantité cible** (idempotent).
  Pour modifier ou retirer une ligne, il faut **l'`id` de la ligne**, sinon erreur 500.
  Le panier est toujours relu avant chaque écriture : le site fait foi.
- **Quantité réelle ≠ demandée** si le stock manque : le client compare les deux.
- **Session** : `connect.sid` dure 24 h. `GET /auth/silent-check-sso` rejoue l'OIDC
  `prompt=none` avec les cookies Keycloak (« Se souvenir de moi »), sans captcha.
- **DataDome** : `x-datadome: protected` est présent partout. Seul un 403 ou 429 avec un lien
  captcha est un blocage : le POC s'arrête alors et demande un humain.

## Catalogue des routes

`docs/API.md` recense environ 120 routes trouvées en anonyme (JS du site, configs publiques,
GET de vérification) : drive, recherche, fiche produit, panier, créneaux, commandes, favoris,
fidélité. Son §5 liste ce qu'il reste à observer **une fois connecté** avec `auchan capture`.

À savoir :
- Les fragments HTML (`/offering-contexts`, `/slot/days/21`…) exigent les en-têtes
  `Accept: application/crest` et `X-Crest-Renderer: <x>-renderer`, sinon ils répondent 404.
- `api.auchan.fr` (passerelle Gravitee : checkout, créneaux, commandes) n'a **pas** été appelé.
  Ce sera une décision explicite, à prendre après la capture connectée. Le POC n'utilise que
  `www.auchan.fr`.

## Sécurité

- `state/` contient tes cookies de session, c'est-à-dire **l'accès à ton compte**. Il est créé
  en `0700`, avec des fichiers en `0600`, et ignoré par git. Ne le copie nulle part.
- `captures/` contient des données personnelles (commandes, adresse). Sont masqués : les
  en-têtes `Cookie`, `Authorization` et `X-Gravitee-Api-Key`, les corps de la page de
  connexion, les JWT, et les champs `*token*`, `*apiKey*`, `*secret*` et `password` (JSON,
  HTML ou formulaire).
- Aucun mot de passe n'est stocké : la connexion se fait à la main dans Chrome.
- Garde-fou : au-delà de 12 unités par ligne, il faut `--force`.

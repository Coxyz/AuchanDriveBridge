# API interne d'auchan.fr : catalogue des routes

> Relevé du 24/11/2026, fait en anonyme et sans compte. Sources : analyse statique des bundles JS (checkout Vue, paquets `@lark/*`, services `lark-*-js-api`, renderers), des configs publiques, et environ 54 GET espacés de 2 s. Aucun blocage DataDome, aucun captcha, aucune limitation de débit constatés.
>
> Ces routes ne sont **pas une API publique**. Elles peuvent changer à chaque déploiement (les chemins `/xch/v8/...-renderer/sav_<date>/` changent souvent, les routes métier beaucoup moins).

**Statuts**
- ✅ **prouvé** : rejoué en HTTP pur (curl), réponse exploitée.
- 🟢 **vérifié anonyme** : un GET anonyme répond, format observé.
- 👁️ **vu dans le JS** : présent dans le code, pas appelé.
- 🔐 **à capturer connecté** : il faut une session connectée pour l'observer (voir §5).

---

## 1. Architecture en bref

| Hôte | Rôle | Particularités |
|---|---|---|
| `www.auchan.fr` | Site « CREST / lark » (Node/Express, micro-frontends AMD). Pages HTML, endpoints JSON et **fragments HTML** | Cookie de session `connect.sid` (24 h). Chaque XHR envoie `X-Requested-With: XMLHttpRequest` |
| `api.auchan.fr` | Passerelle **Gravitee**, utilisée par l'app checkout (Vue) et par xsell | En-têtes `Client-ID`, `X-Gravitee-Api-Key` et `Authorization: Bearer` quand on est connecté (voir §3) |
| `compte.auchan.fr` | **Keycloak**, realm `auchan.fr`. Client du site : `lark-crest` | Formulaire de connexion avec reCAPTCHA et `rememberMe`. Code par e-mail depuis un nouvel appareil |
| `dd.ecom.auchan.fr` | Collecte DataDome | `x-datadome: protected` sur **toutes** les réponses. La config `ddoptions` du checkout surveille les XHR vers `api.auchan.fr` (`replayAfterChallenge: true`) |

**Fragments CREST.** Beaucoup de routes renvoient un fragment HTML. Elles exigent **les deux** en-têtes `Accept: application/crest` et `X-Crest-Renderer: <nom>-renderer`, sinon c'est une **404**. Les noms vus : `cart-renderer`, `journey-renderer`, `geocoding-renderer`, `slot-renderer`, `search-renderer`, `product-renderer`, `content-renderer`, `wishlist-renderer`, `delivery-renderer`, `loyalty-renderer`, `crm-renderer`, `third-party-renderer`.

**Paramètres transverses.** On retrouve partout `journeyId`, `consentId` et `reservationId`, qui viennent des cookies `lark-journey`, `lark-consentId` et `lark-slot` / `lark-reservation`.

---

## 2. Déjà prouvé en HTTP pur (anonyme)

| # | Méthode | Chemin | Body / paramètres | Réponse | Notes |
|---|---|---|---|---|---|
| 1 | GET | `/` | – | HTML | Pose le cookie `datadome` (et `connect.sid`) |
| 2 | POST | `/journey/update` | form-urlencoded : `offeringContext.seller.id`, `offeringContext.channels[0]=PICK_UP`, `offeringContext.storeReference`, `address.zipcode/city/country`, `location.latitude/longitude`, `accuracy=MUNICIPALITY`, `position`, `journeyId` (facultatif) | JSON journey : `id`, `activeContexts[]` (magasin, entrepôt, assortiment, horaires) | ⚠️ **Le cookie `lark-journey=<id>` est posé par le JS** : en HTTP pur, il faut le poser soi-même |
| 3 | GET | `/recherche?text=…` | – | HTML : vignettes `schema.org/Product`, `data-id` = **productId**, `data-offer-id` = **offerId**, `itemprop=price` | Sans journey : « Afficher le prix » et `outOfStock` partout |
| 4 | GET | `/cart/config` | – | JSON : `getCartEndpoint=/cart`, `updateCartEndpoint=/cart/update`, noms de cookies, messages d'erreur | Codes métier ci-dessous |
| 5 | GET | `/cart?cartId=&consentId=` | – | JSON `{revisedItems, cart:{id, version, items[]}, itemsSortedByMostRecent}` | Crée le panier anonyme si besoin |
| 6 | POST | `/cart/update` | JSON `{cartId, items:[{productId, offerId, sellerType:"GROCERY", sellerId, desiredQuantity, desiredType:"DEFAULT"}], consentId, reservationId, mbaAvailabilityNeeded:true}` | Même forme que `/cart` ; `items[].offering.{actualQuantity, maxQuantity, prices.*.amount (centimes)}` | **Quantité absolue**, pas un delta. `cart.version` est incrémenté à chaque écriture |
| 7 | POST | `/cart/update` (retrait) | même body avec `desiredQuantity: 0` **et `id` = id de la ligne du panier** | idem | Sans `id`, **HTTP 500** |

**Codes d'erreur du panier** (`/cart/config`) :
- `99001` à `99005` et `99007` : produit indisponible (`99007` = « suite à votre modification ») ;
- `99006` : quantité maximum atteinte ;
- `401` : un panier sauvegardé existe, il faut se connecter.

**Cookies `lark-*` observés**

| Cookie | Posé par | Rôle |
|---|---|---|
| `lark-journey` | JS | Id du journey (magasin + canal), pour un visiteur non connecté |
| `lark-cart` | JS (`cart-service`) | Id du panier anonyme |
| `lark-consentId` / `lark-consent` | JS consentement | Passé en `consentId` |
| `lark-slot` / `lark-reservation` | slot / cart | Réservation de créneau (`reservationId`) |
| `lark-session`, `lark-browser-uuid`, `lark-cioClientId`, `lark-cioSessionId`, `lark-engineRolloutSessionId` | tracking / recherche | Inutiles pour l'API |
| `lark-use-by-date`, `lark-history` | UI | Notification « date courte », historique de recherche de magasin |
| `datadome` | serveur | Anti-bot : à conserver et renvoyer tel quel |

---

## 3. En-têtes de la passerelle `api.auchan.fr` (lus dans le JS du checkout)

Le client axios est créé dans `/xch/v8/checkout/js/app.<hash>.js` :
- `baseURL` = `window.configuration.apiBaseUrl` (`https://api.auchan.fr`) ;
- `Client-ID: lark-checkout-front` ;
- `X-Gravitee-Api-Key` = `window.configuration.checkoutApiKey`. Cette clé est **publique**, servie par `GET /checkout/config/config.js` : **la relire dynamiquement, ne jamais la coder en dur** ;
- `Authorization: Bearer <token>`, ajouté quand `GET /auth/user-info` renvoie `authenticated: true` avec un `token` ;
- en cas de 401, appel de `GET /auth/force-refresh` puis nouvel essai (3 essais, délai exponentiel) ;
- `X-Lark-Test-Mode`, ajouté si le cookie `lark-test-mode` existe. **Ne pas l'utiliser.**

xsell utilise sa propre clé (`xsellApiKey`), servie par `GET /xsell/config`, dans l'en-tête `X-Gravitee-API-KEY`.

> ⚠️ Pendant ce relevé, la sonde de `api.auchan.fr` avec la clé extraite a été **refusée par le système de permissions** de l'agent. Aucune route de `api.auchan.fr` n'a donc été appelée. Elles sont à observer **depuis le navigateur connecté** (outils de développement du navigateur).

---

## 4. Catalogue par domaine

### 4.1 Authentification et session

| Méthode | Chemin | Paramètres | Connexion requise | Réponse | Usage | Statut |
|---|---|---|---|---|---|---|
| GET | `/auth/config` | – | non | `{"url":"https://compte.auchan.fr/auth","realm":"auchan.fr"}` | Config Keycloak | 🟢 |
| GET | `/auth/user-info` | – | non (renvoie `authenticated:false`) | `{"authenticated":false,"skipCheckSso":false}` ; connecté : `authenticated:true`, `token` (jeton d'accès, ≈ 35 min), `expiry` (epoch), `rcw_id` (identifiant du compte) et des données personnelles | **État de la session** ; source du Bearer pour `api.auchan.fr` | ✅ |
| GET | `/auth/force-refresh` | – | oui | 2xx ; 401 si la session est perdue | Renouvelle le jeton d'accès **et** le cookie `connect.sid` (24 h, glissant) : **entretien de session** de l'intégration | ✅ |
| GET | `/auth/login/{redirect}` (ex. `/auth/login/2F`) | – ; retour : `auth_callback=1&state&session_state&code` | non | 302 vers Keycloak `…/protocol/openid-connect/auth?client_id=lark-crest&state…&redirect_uri=…&scope=openid&response_type=code` (pas de PKCE) | Lance l'OIDC, puis consomme le code au retour (voir §10) | ✅ |
| GET | `/auth/silent-check-sso` | – | cookies Keycloak de `compte.auchan.fr` | HTML (iframe) ; suivi des redirections, crée une session www | Reconnexion silencieuse du POC (§7). **Inutilisable par l'intégration**, qui n'a que les cookies `www` | ✅ (POC) |
| GET | `/customer/ajax/userinfo` | – | non | `{"loggedIn":false}` | Test « suis-je connecté ? » le plus simple | 🟢 |
| GET | `/customer/ajax/userinfo-tracking` | – | non | `{"loggedIn":false,"newCustomer":false}` | Idem, avec champs de tracking | 🟢 |
| POST | `compte.auchan.fr/auth/realms/auchan.fr/login-actions/authenticate?session_code&execution&client_id&tab_id` | form : `username`, `password`, `rememberMe`, `credentialId`, `g-recaptcha-response` | – | 302 | **Connexion. NE PAS automatiser** (reCAPTCHA) : elle se fait à la main | 👁️ (page) |
| – | `compte.auchan.fr/auth/realms/auchan.fr/protocol/openid-connect/{auth,token,userinfo,logout,registrations,login-status-iframe.html,3p-cookies/step1.html}` et `/.well-known/openid-configuration` | – | – | – | Endpoints OIDC standard (adaptateur keycloak-js) | 👁️ |

### 4.2 Magasin, mode de retrait (« journey »)

| Méthode | Chemin | Paramètres | Connexion requise | Réponse | Usage | Statut |
|---|---|---|---|---|---|---|
| GET | `/journey` | – (cookie `lark-journey`) | non | JSON journey complet (15 ko) | **Vérifier le magasin actif** avant chaque tâche | 🟢 |
| POST | `/journey/update` | voir §2 | non | JSON journey | **Choisir le drive** | ✅ |
| GET | `/journey/locator/configuration` | – | non | JSON : `endpoints` (franchisés, ex. Schiever → `auchan.bi1drive.fr`), `storeReferenceOverride`, `contextOverride` (Deliveroo) | Détecter un drive hors auchan.fr | 🟢 |
| GET | `/journey/locator/search` | `sellerType=GROCERY&hasProductReferences=true&deliveryChannels=PICK_UP,SHIPPING&hasCatering=false` | non | HTML (fenêtre de choix) | Ouvre le sélecteur | 👁️ (capturé dans le navigateur) |
| GET | `/geocoding/autocomplete` | `query=75015` · fragment `geocoding-renderer` | non | HTML : suggestions avec `data-zipcode/city/country/latitude/longitude/accuracy/position` | Code postal → coordonnées | 🟢 |
| GET | `/offering-contexts` | `address.zipcode`, `address.city`, `address.country`, `location.latitude`, `location.longitude`, `accuracy`, `position`, `sellerType=GROCERY`, `hasCatering=false`, `filters.pos`, `filters.slots`, `filters.validStoreReferences`, `channels=PICK_UP,SHIPPING` · fragment `journey-renderer` | non | HTML : un `<form class="journeyChoice">` par drive, avec les inputs `sellerId`, `channels`, `storeReference`, `express` et `data-store-name` | **Lister les drives proches** et récupérer ce qu'il faut pour `/journey/update` | 🟢 |
| GET | `/journey/search` | `address…` ou `location…`, `accuracy` | non | JSON | Recherche de contextes en JSON | 👁️ |
| GET | `/journey/search/point-of-service` | ? | non | JSON | Recherche par point de retrait | 👁️ |
| GET | `/journey/reverse-geocoding` | `location`, `accuracy=MUNICIPALITY` | non | JSON adresse | Coordonnées → adresse | 👁️ |
| ? | `/journey/clear` | – | – | – | Réinitialise le journey | 👁️ |
| GET | `/journey/locator/switch`, `/journey/locator/external-switch`, `/journey/locator/shipping`, `/journey/locator/auchan-green` | – | – | HTML (fenêtres) | Changement de drive, bascule vers un site externe, livraison | 👁️ |
| GET | `/pickup-locator/autocomplete`, `/pickup-locator/geocode` | `query` | – | ? | Points relais (livraison) | 👁️ |
| GET | `api.auchan.fr/checkout/v1/journey` | `journeyId` | ? | JSON | Journey côté checkout | 👁️ |
| PATCH | `api.auchan.fr/checkout/v1/journey` | body journey | ? | JSON | Modifier le journey depuis le checkout | 👁️ |

### 4.3 Recherche, catalogue, fiche produit

| Méthode | Chemin | Paramètres | Connexion requise | Réponse | Usage | Statut |
|---|---|---|---|---|---|---|
| GET | `/recherche` | `text` | non | page HTML (vignettes) | Recherche | ✅ |
| GET | `/search-primary` | `text` **ou** `categoryId=n01010101`, `x-cms-page-template=PRODUCT_LIST_PAGE_TEMPLATE`, `x-cms-keywords`, `x-cms-page-type=SEARCH`, `x-cms-ua-device=MOBILEFIRST` | non | fragment HTML (grille) | Grille plus légère que la page complète | 👁️ (capturé dans le navigateur) |
| GET | `/search-infinite` | idem, plus `page=N` | non | fragment HTML | **Pagination** (défilement infini) | 👁️ (capturé dans le navigateur) |
| GET | `/{rayon}/…/ca-{id}` (ex. `/oeufs-produits-laitiers/cremerie-oeufs-laits/lait-demi-ecreme/ca-n01010101`) | – | non | page HTML (vignettes, filtres `brand`, `averageoverallrating`…) | Parcourir un rayon | 🟢 |
| GET | `/navigation` · fragment `content-renderer` | – | non | HTML : arbre des rayons (`data-navigation-node-id`, `data-root-link`) | **Liste des rayons** | 🟢 |
| GET | `/navigation/sub-levels` | `navigationNodeId` | non | HTML | Sous-rayons | 👁️ |
| GET | `/suggest` · fragment `search-renderer` | `text` | non | HTML : suggestions (mots-clés, rayons, produits) | Autocomplétion | 🟢 |
| GET | `/buzzwords` | – | non | HTML | Mots-clés tendance | 👁️ (404 sans en-têtes CREST, non retesté) |
| GET | `/filters`, `/filters/content/:filterId` | `?…` | non | HTML | Facettes de filtres | 👁️ |
| GET | `/{slug}/pr-{ref}` (ex. `/lactel-vita-vie-lait-12-vitamines/pr-C1815434`) | – | non | page HTML : `productId` (`data-product-id`), **EAN** (`data-flix-ean`), nutrition, marque, avis | Fiche produit, correspondance EAN ↔ productId | 🟢 |
| GET | `/pr-{ref}` (ex. `/pr-C1163407`) | – | non | 301 vers `/{slug}/pr-{ref}`, page HTML de la fiche | **Fiche produit** (action `detail`, `CatalogApi.detail`) | ✅ (02/12/2026, lecture seule) |
| GET | `/product/{productId}` · fragment `product-renderer` | `productWrapperMode=COLUMN` | non | HTML : vignette `article` du produit, lien `a[href*="/pr-"]` | **Référence de fiche d'un productId** (ligne du panier, qui n'a pas de référence) : `CatalogApi.product_reference` | ✅ (02/12/2026, lecture seule) |
| GET | `/product/{productId}/offer-selector` · fragment `product-renderer` | – | non | HTML : `data-offer-id`, `data-seller-id`, `data-seller-type`, `data-stock`, `data-sales-restriction`, `data-offer-with-delay` | **Offre et stock d'un produit** dans le drive courant, sans passer par la recherche | 🟢 |
| GET | `/product/{productId}/offer-switch`, `/modal/weight-info` | – | non | HTML | Changer d'offre ; info poids variable | 👁️ |
| GET | `/product-page`, `/product-gallery/…` | – | non | HTML | En-tête de fiche, galerie | 👁️ |
| GET | `fragment/coupon/markup` · `fragment/coupon/{id}` | `productIdsCallOrigins` | ? | HTML | Coupons / promos par produit | 👁️ |

### 4.4 Panier

| Méthode | Chemin | Paramètres / body | Connexion requise | Réponse | Usage | Statut |
|---|---|---|---|---|---|---|
| GET | `/cart/config` | – | non | JSON | Config | ✅ |
| GET | `/cart` | `cartId`, `consentId` | non (anonyme) | JSON | Lire le panier | ✅ |
| POST | `/cart/update` | JSON, voir §2 | non (anonyme) | JSON | Fixer une quantité, retirer | ✅ |
| GET | `/fragment/layer/mini-cart/content` · fragment `cart-renderer` | – | non | HTML mini-panier | Affichage | 🟢 |
| GET | `/cart-renderer/cart/loyalty-caution/config` | – | non | JSON `{enabled, minimumAmount:100, …}` | Alerte fidélité | 🟢 |
| GET | `/fragment/caution/layer`, `/fragment/layer/mixed`, `/fragment/modal/offer-with-delay` | – | – | HTML | Fenêtres d'avertissement (panier mixte, préparation longue) | 👁️ |
| GET | `api.auchan.fr/checkout/v1/carts/mine` | `userAgentCartId`, `journeyId`, `consentId`, `reservationId` | Bearer si connecté | JSON panier | **Panier du compte connecté** | 👁️ / 🔐 |
| PATCH | `api.auchan.fr/checkout/v1/carts/{cartId}` | body `{}` ; `journeyId`, `consentId`, `reservationId` | idem | JSON | Recalcul du panier | 👁️ |
| DELETE | `api.auchan.fr/checkout/v1/carts/{cartId}` | `journeyId`, `consentId` | idem | – | **Vider le panier** | 👁️ |
| POST | `api.auchan.fr/checkout/v1/carts/{cartId}/items` | body = liste d'items (format à capturer) ; `journeyId`, `consentId`, `reservationId` | idem | JSON | Ajout et modification de quantité côté checkout | 👁️ / 🔐 |
| HEAD | `api.auchan.fr/checkout/v1/carts/{cartId}/items/{itemId}/substitutes` | `journeyId`, `consentId` | idem | statut HTTP | Un substitut existe-t-il ? | 👁️ |
| GET | `api.auchan.fr/checkout/v1/carts/{cartId}/discount-markup` | `journeyId`, `consentId` | idem | JSON | Remises appliquées | 👁️ |
| GET | `/xsell/config` | – | non | JSON `{baseUrl, xsellApiKey}` | Clé xsell | 🟢 |
| GET | `api.auchan.fr/xsell/v0/substitutions/availability` | `productIds` (csv), `activeContexts` · `X-Gravitee-API-KEY` | non | JSON | **Produits de remplacement** en cas de rupture | 👁️ |
| GET | `api.auchan.fr/xsell/v0/cross-sell/availability/` | idem | non | JSON | Produits associés | 👁️ |
| GET | `/xsell/modal/substitution/`, `/xsell/modal/cross-sell/` | – | – | HTML | Fenêtres | 👁️ |

#### Écriture groupée : plusieurs articles dans un seul `POST /cart/update` (vérifié le 26/11/2026)

Test sur un compte connecté (compte de test, panier vide au départ), en HTTP pur :

1. Ajout groupé : un seul `POST /cart/update` avec `items` = 2 entrées
   `{productId, offerId, sellerType:"GROCERY", desiredQuantity:1, desiredType:"DEFAULT", sellerId}`
   (sans `id` : lignes absentes). Réponse **200**, clés `cart`, `itemsSortedByMostRecent`, `revisedItems` ;
   les 2 lignes présentes (`desired = actual = 1`), chacune avec son `id` de ligne, `revisedItems` vide,
   `cart.version` + 1 (**une seule** incrémentation pour les 2 articles).
2. Relecture `GET /cart` : identique à la réponse de l'écriture.
3. Retrait groupé : un seul `POST /cart/update` avec les 2 entrées en `desiredQuantity: 0` + `id` de la
   ligne. Réponse **200**, panier vide, `cart.version` + 1.
4. Relecture : panier identique au panier de départ.

**Conclusion** : l'écriture groupée est acceptée, en ajout comme en retrait (`CartApi.update` prend une liste
d'articles). Non observé : la réponse d'Auchan à un lot qui mélange un article valide et un article refusé.

### 4.5 Créneaux de retrait

| Méthode | Chemin | Paramètres / body | Connexion requise | Réponse | Usage | Statut |
|---|---|---|---|---|---|---|
| GET | `/fragment/slot` · fragment `slot-renderer` | `displayMode=CHECKOUT_CART` | non (vide en anonyme) | HTML ; « Pas de créneau disponible » en anonyme | Encart du créneau | 🟢 / 🔐 |
| GET | `/slot/days/21` · fragment `slot-renderer` | `reopenJourneyModal` | non | HTML : fenêtre « Réservation de créneau » + `<form id="slot-reservation-form" method="POST">`. Les créneaux sont dans `window.G.slots` | **Lister les créneaux sur 21 jours** | 🟢 / 🔐 |
| POST | `/slot/reserve` | query `reservationId`, `journeyId`, `deliveryZoneId` ; champs du formulaire (radios `.reservation__slotInput`, `selectedSlotId`) **à capturer** | probablement oui | ? (pose `lark-slot`) | **Réserver un créneau** | 👁️ (`action` du formulaire) / 🔐 |
| GET | `api.auchan.fr/checkout/v1/slots/reservations` | – | Bearer | JSON | Réservations en cours | 👁️ |
| GET | `api.auchan.fr/checkout/v1/slots` | `reservationId` | Bearer | JSON créneau | Détail d'une réservation | 👁️ |
| GET | `api.auchan.fr/checkout/v1/orders/{orderId}/delivery/{consignmentId}/slots` | – | Bearer | JSON | Créneaux pour une commande en cours | 👁️ |
| PUT | `api.auchan.fr/checkout/v1/orders/{orderId}/delivery/{consignmentId}/slots/reservation` | body créneau | Bearer | JSON | Réserver depuis le checkout | 👁️ |
| DELETE | `api.auchan.fr/checkout/v1/orders/{orderId}/consignments/{consignmentId}/reservations/{reservationId}` | – | Bearer | – | Libérer un créneau | 👁️ |

### 4.6 Checkout et commande (`api.auchan.fr`) : préparation seulement, **jamais le paiement**

| Méthode | Chemin | Usage | Statut |
|---|---|---|---|
| GET | `/checkout/config/config.js` (www) | Config : `apiBaseUrl`, `checkoutApiKey`, `keycloak*`, `payonBaseUrl` | 🟢 |
| GET | `/checkout/v1/configuration/recaptcha` | Config reCAPTCHA du checkout. **Un reCAPTCHA est probable à la validation** | 👁️ |
| GET | `/checkout/v1/configuration/loyalty` | Config fidélité | 👁️ |
| POST | `/checkout/v1/orders` | Crée le **brouillon de commande** depuis le panier | 👁️ / 🔐 |
| GET | `/checkout/v1/orders/{id}` · `/checkout/v2/orders/{id}` · `/checkout/v1/orders/{id}/status` | Lire la commande et son statut | 👁️ |
| GET | `/checkout/v1/orders/{id}/delivery/{cid}/delivery-methods` | Modes de livraison | 👁️ |
| PUT / DELETE | `/checkout/v1/orders/{id}/delivery/{cid}/delivery-method` | Choisir ou retirer un mode | 👁️ |
| POST / PATCH / DELETE | `/checkout/v1/orders/{id}/delivery/{cid}/address` | Adresse de livraison | 👁️ |
| PUT | `/checkout/v1/orders/{id}/delivery/{cid}/door-step-delivery-info` | Infos de livraison | 👁️ |
| PUT | `/checkout/v1/orders/{id}/delivery/{cid}/validation` | Valider une livraison | 👁️ |
| PUT | `/checkout/v1/orders/{id}/delivery/reopen` | Rouvrir | 👁️ |
| PATCH | `/checkout/v1/orders/{id}/invoice-address` | Adresse de facturation | 👁️ |
| PUT / DELETE | `/checkout/v1/orders/{id}/vouchers/{code}` | **Codes promo** | 👁️ |
| POST | `/checkout/v1/orders/{id}/terms-of-services` | Acceptation des CGV : **humain uniquement** | 👁️ |
| GET | `/checkout/v2/orders/{id}/payment-methods` (base www) | Moyens de paiement : **ne pas automatiser** | 👁️ |
| POST / PUT / DELETE / GET | `/checkout/v1/orders/{id}/payment/{payon/checkout, paypal/registration, registered-payments/{rid}, on-delivery, loyalty-debit, gift-card}`, `…/balance/{n}`, `…/payment/{transactionId}` · `/checkout/v2/internal/session/{id}/activate` | Paiement : **hors périmètre, ne pas toucher** | 👁️ |
| – | Pages `/checkout/cart/`, `/checkout/cart/next`, `/checkout/order/{orderId}/confirmation/next` | Parcours UI | 🟢 (`/checkout/cart/`) |

### 4.7 Commandes passées, compte, favoris, listes

| Méthode | Chemin | Usage | Statut |
|---|---|---|---|
| GET | `/client/mes-commandes` | Historique des commandes (redirige vers la connexion en anonyme) | 🟢 302 / 🔐 |
| GET | `/client/mes-commandes/AROM-{ref}` | Détail d'une commande (référence back-office `AROM-…`) | 👁️ / 🔐 |
| GET | `/customer/fragment/order-live-tracking?orderInfos=AROM-…` | Suivi de commande en direct | 👁️ |
| GET | `/client/mes-produits-preferes` | **« Mes produits préférés »** (automatique, d'après les commandes) : produits déjà rendus + catégories différées (`ListsApi.frequent_products`, voir § 9) | ✅ (02/12, lecture) |
| GET | `/wishlist/ajax/category/{id}?activeContexts=…&newFav=true` | Une catégorie différée de « Mes produits préférés » (crest `wishlist-renderer`) | ✅ (02/12, lecture) |
| GET | `/client/accueil`, `/client/panel`, `/customer/modal/address` | Compte | 👁️ |
| GET | `api.auchan.fr/checkout/v1/customer/addresses` | Adresses (`orderId`, `consignmentId` facultatifs) | 👁️ |
| GET | `/wishlist/ajax/configuration` | Config des listes (endpoints, messages) | 🟢 |
| GET | `/wishlist/modal/add-to-list?productId=` | Fenêtre « ajouter à une liste » (crest `wishlist-renderer`) : formulaire `formAddToList` | 🟢 (01/12, lecture) |
| POST | `/wishlist/ajax/list-add-item/` | **Ajouter un produit à une liste** (`ListsApi.add_product`) ; format déduit du formulaire, **confirmé par l'essai réel du 01/12** (voir § 8) | ✅ |
| ? | `/wishlist/ajax/add-to-save-for-later`, `/wishlist/ajax/list-remove-item`, `/wishlist/fragment/save-for-later` | Mettre de côté, retirer d'une liste | 👁️ |
| GET | `api.auchan.fr/checkout/v1/customer/wishlists` | **Listes de courses** du compte | 👁️ / 🔐 |
| POST | `api.auchan.fr/checkout/v1/customer/wishlists` | Créer une liste | 👁️ |
| POST | `api.auchan.fr/checkout/v1/customer/wishlists/{id}/items` | Ajouter le panier (ou des articles) à une liste | 👁️ |

### 4.8 Fidélité (Waaoh)

| Méthode | Chemin | Usage | Statut |
|---|---|---|---|
| HEAD / GET | `api.auchan.fr/checkout/v1/loyalty/cards` | Carte fidélité, cagnotte | 👁️ / 🔐 |
| POST | `api.auchan.fr/checkout/v1/customer/{id}/pin` | Code PIN fidélité : **ne pas automatiser** | 👁️ |
| GET | `/loyalty/modal/have-card`, `/loyalty/modal/reset-pin/`, `/fragment/create-card-banner?loyaltyAmount=` | Fenêtres fidélité | 👁️ |

### 4.9 À ignorer (tracking, pub, tiers)

`api.auchan.fr/tracking/v1/tracking`, `api.auchan.fr/constructor/*` (télémétrie du moteur Constructor.io), `api.auchan.fr/kamino/*` (publicité), `api.auchan.fr/third-party/merchandising/*`, `/third-party/config`, `/third-party/modal/dsa`, iAdvize, Valiuz (`consent.valiuz.com`), GTM, OneTrust.

---

## 5. À capturer une fois connecté (mode capture du POC)

Liste établie pendant le POC (son mode capture, avec un Chrome connecté, a été retiré du dépôt). Enregistrer les requêtes `www.auchan.fr` (hors `/xch`, `/asset*`, tracking) et `api.auchan.fr`. Pour chaque point, relever méthode, URL, en-têtes utiles, body et réponse :

1. **Le jeton.** `GET /auth/user-info` connecté : la réponse contient-elle un `token` ? Forme JWT et `exp` ? Durée de validité ? Effet de `GET /auth/force-refresh` ?
2. **Panier connecté.** Le site continue-t-il d'utiliser `www /cart` et `/cart/update`, ou passe-t-il à `api /checkout/v1/carts/mine` et `POST /checkout/v1/carts/{id}/items` ? Body exact de `items`. Le cookie `lark-cart` reste-t-il ? Comment le panier anonyme fusionne-t-il au login ?
3. **Le panier apparaît-il dans l'app du téléphone** après un ajout fait en HTTP pur ?
4. **Créneaux.** HTML de `/slot/days/21` connecté : structure de `window.G.slots`, noms des inputs radio, puis **body et réponse de `POST /slot/reserve`**. Cookie `lark-slot` / `lark-reservation` posé ? Durée de la réservation (le message « réservé pendant … ») ?
5. **Commande, jusqu'à la page de paiement exclue.** `/checkout/cart/next` puis `POST /checkout/v1/orders` (body). Ensuite `GET …/delivery/{cid}/slots` et `PUT …/slots/reservation`. **S'arrêter avant** `terms-of-services` et `payment/*`. Un reCAPTCHA apparaît-il (`/checkout/v1/configuration/recaptcha`) ?
6. **Historique.** Que charge `/client/mes-commandes` (HTML ou JSON) ? Détail `AROM-…`. Existe-t-il une route « remettre la commande au panier » (action de tracking `reorder_details` vue dans la config) ?
7. **Favoris.** `/client/mes-produits-preferes` : page HTML + un fragment par catégorie différée, sans pagination
   (relevé le 02/12/2026, voir § 9).
8. **Listes.** `GET api /checkout/v1/customer/wishlists` : format.
9. **Fidélité.** `GET api /checkout/v1/loyalty/cards` : solde de la cagnotte.
10. **Durée de session.** `Max-Age` de `connect.sid`, `KEYCLOAK_IDENTITY`, `KEYCLOAK_SESSION`, `KEYCLOAK_REMEMBER_ME`, `AUTH_SESSION_ID`. Après expiration de `connect.sid`, `GET /auth/login/2F` reconnecte-t-il **sans mot de passe** grâce aux cookies Keycloak ?
11. **DataDome sur `api.auchan.fr`.** Les XHR vers `api.auchan.fr` sont surveillés (`ajaxListenerPath`). Un appel rejoué hors navigateur avec les mêmes cookies et en-têtes passe-t-il, ou faut-il le faire depuis la page (`page.evaluate(fetch)`) ?
12. **Code e-mail « nouvel appareil ».** Se déclenche-t-il pour le profil Playwright ? Une seule fois ?

---

## 6. Anomalies et remarques du relevé

- Environ 54 requêtes GET à 2 s d'intervalle : **aucun 403, aucun captcha, aucune limitation de débit**.
- Les fragments répondent **404** sans `Accept: application/crest` et `X-Crest-Renderer` : cela explique les 404 de `/fragment/slot` et `/geocoding/autocomplete` lors des premiers essais.
- Aucune route de `api.auchan.fr` n'a été appelée (sonde refusée par les permissions de l'agent, voir §3).
- Les clés publiques (`checkoutApiKey`, `xsellApiKey`, etc.) sont volontairement **absentes** de ce document : les relire à l'exécution depuis `/checkout/config/config.js` et `/xsell/config`.
- Certains drives ne sont pas sur auchan.fr (franchise Schiever → `auchan.bi1drive.fr`, contextes Deliveroo) : voir `/journey/locator/configuration`.

---

## 7. Constats sur un compte connecté (24/11/2026)

Testé sur un vrai compte (drive en retrait), uniquement en **HTTP pur** (httpx), sans navigateur :

| Constat | Détail |
|---|---|
| ✅ Session sans navigateur | Les seuls cookies Keycloak de `compte.auchan.fr` (`KEYCLOAK_IDENTITY`, `KEYCLOAK_SESSION`, `KEYCLOAK_REMEMBER_ME`, `AUTH_SESSION_ID`, `KC_AUTH_SESSION_HASH`) suffisent. `GET /auth/silent-check-sso` (suivi des redirections) crée une **nouvelle** session www (`connect.sid`) connectée. Pas de mot de passe, pas de captcha, pas de JS. |
| ✅ Drive du compte | `GET /journey` renvoie le drive enregistré sur le compte (côté serveur, pas besoin du cookie `lark-journey`). |
| ✅ Panier du compte | `GET /cart` **sans** `cartId` renvoie le panier du compte. Ajouter et retirer par `POST /cart/update` fonctionne comme en anonyme (retrait = `desiredQuantity: 0` + `id` de la ligne). `api.auchan.fr` n'est pas nécessaire pour le panier. |
| ⚠ Recherche redirigée | Certains mots-clés renvoient un **301** vers une page catégorie (ex. « lait demi-écrémé » → `/…/ca-n01010101?redirect_keywords=…`). Ces pages contiennent les mêmes vignettes : il faut suivre les redirections. |
| ✅ Chrome dédié sans mot de passe | Copier les cookies Keycloak dans le profil Playwright, puis naviguer vers `/auth/login/2F` : Keycloak renvoie aussitôt vers le site, connecté. |
| ✅ DataDome | Aucun blocage sur environ 40 requêtes connectées, avec 1,2 à 2,5 s entre deux requêtes. |

Cette reconnexion par `silent-check-sso` exige les cookies Keycloak de `compte.auchan.fr` : l'intégration Home
Assistant ne les a pas (elle ne garde que les cookies `www`) et entretient sa session par `GET /auth/force-refresh`
(§10). Toujours à établir : durée de vie maximale de la session entretenue ainsi.

---

## 8. Routes capturées en navigation connectée (24/11/2026)

Deux captures réseau faites avec l'outil de capture du POC (retiré depuis), 436 requêtes, toutes en 200 ou 201, **aucun blocage DataDome**.
Jetons et clés étaient masqués dans les fichiers de capture. Rien de personnel n'est repris ici.

### Créneaux

| Besoin | Route | Effet de bord | Notes |
|---|---|---|---|
| **Prochain créneau** | `GET /fragment/slot?displayMode=JOURNEY_BUTTON&loading=false` | aucun | Fragment HTML (en-têtes crest), contient « Dès <jour> <heure> ». Idéal pour Home Assistant. ✅ codé (lecture seule) : `AccountApi.next_slot()`, capteur « Prochain créneau » ; crest `slot-renderer`, seul `displayMode=JOURNEY_BUTTON` est envoyé ; le texte est lu dans `.slot-selector__status`. |
| Liste des créneaux | `GET /slot/days/21?displayMode&orderUuid&consignmentId` | aucun, mais exige un **brouillon** | HTML ; `orderUuid` et `consignmentId` viennent du brouillon de commande. |
| Réservations en cours | `GET api…/checkout/v1/slots/reservations` | aucun | Liste (vide sans réservation). |
| Réserver | `PUT api…/checkout/v1/orders/{orderId}/delivery/{consignmentId}/slots/reservation` | **réserve** | Vu dans le JS, **volontairement non testé**. |

### Checkout (préparation seulement, jamais le paiement)

| Route | Effet de bord | Notes |
|---|---|---|
| `GET api…/checkout/v1/carts/mine?consentId` | aucun | Panier vu par le checkout : `items`, `sections`, `prices`, `earliestDeliveryDate`, `invalidSlots`, `unfitItems`, `coupons`, `version`… |
| `PATCH api…/checkout/v1/carts/{cartId}` (corps `{}`) | recalcul | Envoyé au passage en checkout. |
| `POST api…/checkout/v1/orders` | **crée un brouillon** | Corps : instantané du panier checkout (`id`, `version`, `prices`, `consentId`, `sessionId`, `origin: "LARK"`, `timeZone`, `customerLanguage`, `discountFailsoftMode`). Réponse 201 `{id, callbackUrl}`. C'est ce que fait « Valider mon panier ». |
| `GET api…/checkout/v1/orders/{orderId}` et `…/status` | aucun | `state: "DRAFT"`, `draft: true`, `consignments`, `payments`, `toBePayed`… ; statut `UP_TO_DATE`. |

**En-têtes `api.auchan.fr`** : `Accept`, `Authorization: Bearer <token>`, `Client-ID`, `X-Gravitee-Api-Key`.
Le jeton se trouve dans `GET /auth/user-info` (champs `token` et `expiry`) une fois connecté. La clé
Gravitee est publique, servie par la configuration du site : ne jamais la coder en dur.

> Constat : entrer dans le checkout crée un **brouillon de commande** (`DRAFT`) côté Auchan.
> Il ne déclenche aucun paiement et ne réserve aucun créneau, mais c'est un effet de bord.
> Tout ce qui crée un brouillon doit être une action explicite, jamais une lecture : l'intégration n'en fait aucun.

### Favoris, listes, compte, fidélité

| Besoin | Route | Format |
|---|---|---|
| Favoris (page) | `GET /client/mes-produits-preferes` | HTML (`ListsApi.frequent_products`, voir § 9) |
| Favoris par rayon | `GET /wishlist/ajax/category/{nodeId}?activeContexts&newFav` (ex. `n10`, `n12`, `n1203`) | Fragment HTML avec les mêmes vignettes produit que la recherche, marquées `data-list="frequent_products"` (`parse_frequent_fragment`) |
| Favoris (carrousels) | `GET /wishlist/fragment/carousel/cart`, `GET /wishlist/fragment/save-for-later` | Fragment HTML |
| Ajouter à une liste (fenêtre) | `GET /wishlist/modal/add-to-list?productId=` avec `Accept: application/crest` et `X-Crest-Renderer: wishlist-renderer` (lu le 01/12, lecture seule) | Fragment HTML : `<form class="formAddToList" action="/wishlist/ajax/list-add-item/" method="POST">`, champs cachés `productId` et `wishlistId` (identifiant de la liste, le même que `data-list-id`) |
| Ajouter à une liste (envoi) | `POST /wishlist/ajax/list-add-item/`, corps `application/x-www-form-urlencoded` `productId=…&wishlistId=…`, en-tête `X-Requested-With: XMLHttpRequest` (`ListsApi.add_product`) | **Déduit du formulaire, confirmé par l'essai réel du 01/12** (produit ajouté à la liste) ; le corps de la réponse n'est pas exploité. L'intégration tient tout 2xx pour un succès (corps ignoré), 401 pour une session perdue, ≥ 400 pour une erreur, et ne compte pas une redirection comme un succès. Messages d'erreur du site (`error-add`, `401` : connexion requise) dans `GET /wishlist/ajax/configuration` (JSON) |
| Listes de courses | `GET /client/mes-listes-de-courses` | HTML : un bouton par liste avec `data-list-id` et `data-list-name` (utilisé par `ListsApi.lists`) |
| Produits d'une liste | `GET /client/mes-listes-de-courses/{id}` | HTML : vignettes produit `data-list="shopping_list_detail"`, même structure que la recherche (`ListsApi.products`) |
| Historique des commandes | `GET /client/mes-commandes?days={n}` (filtres du site : 10, 30, 90, 180 ; `?year=`) | HTML : `li.t-orders__item` avec `data-fetch="/customer/async/orders/details/AROM-{n}/{n}/false"`, lien `/client/mes-commandes/AROM-{n}/{n}`, état `span.a-simplifiedState__label` (« Retirée », « Annulée ») ; page vide `t-orders__empty` / `o-noOrders` (utilisé par `OrdersApi.recent`) |
| Compte | `GET /client/accueil` (+ `/current-order`, `/customer-infos`, `/loyalty-infos`), `GET /customer/async/orders/count`, `GET /customer/async/withdrawal` | HTML |
| Fidélité | `GET /fidelite/accueil`, `GET /loyalty/async/account/menu-inner`, `GET api…/checkout/v1/loyalty/cards`, `GET api…/checkout/v1/configuration/loyalty` | HTML / JSON |
| Coupons | `GET /coupon/config` → `api.auchan.fr/lark-coupon/coupons/v1` ; `GET /fragment/coupon/markup?productIdsCallOrigins` | JSON / HTML |
| Substitutions (rupture) | `GET api…/xsell/v0/substitutions/availability?productIds&activeContexts` | JSON |
| Rayons | pages `/…/ca-{id}`, pagination `GET /search-infinite?categoryId&page&shopContext…`, sous-rayons `GET /navigation/sub-levels?navigationNodeId` | HTML |

### Pas encore capturé

- **Détail d'une commande** (`/client/mes-commandes/AROM-…`, fragment `/customer/async/orders/details/…`) : non lu.
- **Réservation de créneau et paiement** : volontairement non testés.
- **Détail HTML des créneaux** : tronqué dans ces captures. La capture garde désormais le HTML
  complet de `/slot/`, `/fragment/slot` et `/wishlist/`.

---

## 9. Fiche produit, favoris, fidélité, images (lecture seule, testé connecté le 24/11/2026)

Tout est en **HTTP pur**, sans effet de bord. Ce sont des pages HTML : la recherche n'a trouvé
aucune API produit JSON côté www.

### Fiche produit : `GET /{slug}/pr-{ref}`

- `GET /pr-C1815434` (sans slug) redirige (301) vers l'URL complète : la référence suffit.
- Bloc principal `.productWrapper` (schema.org `Product`) :
  - nom : `meta[itemprop=name]`, marque : `[itemprop=brand]`, prix : `meta[itemprop=price]`,
    disponibilité : `meta[itemprop=availability]` ;
  - prix au kg ou au L : texte de `.product-price__container` ; contenance : `.product-attribute` ;
  - note : `meta[itemprop=ratingValue]` et `[itemprop=reviewCount]`.
- **Identifiants** : `productId` = `.product-gallery[data-id]` ; **EAN** = `[data-flix-ean]` ;
  `[data-product-ref]` et `[data-product-sku]`.
- **Offre et stock dans le drive** : `.quantity-selector[data-product-id="<productId>"]`
  (`data-offer-id`, `data-seller-id`, `data-stock`, `data-delivery-channel`). Il faut cibler le
  `productId` : la page contient d'autres vignettes (« Vous pourriez aussi aimer »).
- **Fil d'Ariane** : `[itemprop=itemListElement] [itemprop=name]`.
- **Sections** : `.product-description__block` → `h2.product-description__title` (Description,
  Caractéristiques…). Chaque caractéristique est dans `.product-description__feature-wrapper`
  → `h3.product-description__feature-title`, puis :
  - des valeurs simples (`.product-description__feature-value`) ;
  - ou des paires dans `.product-description__feature-group-wrapper`
    (`.product-description__feature-label` + valeurs).
  - Le site répète parfois le libellé dans la valeur (« Ingrédients : Ingrédients : … ») : à retirer.
- **Nutrition** : `table.nutritionals__table` → lignes (nutriment, pour 100 g|ml, % des apports).
  Absente pour les produits frais.

#### Usage par l'intégration (0.7.0, action `detail`, relevé lecture seule du 02/12/2026)

- Ligne du panier (`product_id` seulement) : `GET /product/<productId>?productWrapperMode=COLUMN` avec
  `Accept: application/crest` + `X-Crest-Renderer: product-renderer` → vignette `article` dont le lien
  `a[href*="/pr-"]` donne la référence ; puis `GET /pr-<ref>` (redirection suivie). Résultat de recherche : la
  référence est connue, une seule requête.
- Champs lus (`core/parsing/product.py`) : bloc `.product__wrapper` (absent → page non reconnue) ; productId
  `.offer-selector[data-id]` ; nom `.offer-selector__name--large h1` ; marque `.offer-selector__brand` ; contenance
  `.offer-selector__attributes .product-attribute` ; prix `meta[itemprop=price]`, prix au kilo
  `.product-price--smaller span` ; images : médias CDN de `.product-gallery` (pictogrammes exclus) ; Nutri-Score
  `.product-nutriscore img[alt]` (« Note Nutriscore du produit = A ») ; note et avis dans `.offer-selector__rating` ;
  description : bloc « Description » (sinon `.offer-selector__description`) ; bloc « Caractéristiques » : sections
  (« Contact » écarté), tableau nutritionnel (base lue dans l'en-tête « Pour 100,0 g|ml » → « 100 g »), EAN dans
  « Réf / EAN : 646937 / 3254566469376 » (sinon `[data-flix-ean]`).
- Référence inconnue : 404 (vignette ou page) → « produit introuvable ».

### Images

- Galerie : `.product-gallery`. Les vignettes de recherche et de favoris portent aussi l'image.
- Il y a en pratique **une photo par produit**. Le JSON du panier liste 22 entrées, mais c'est la
  même image en différentes tailles.
- CDN public : `https://cdn.auchan.fr/media/<mediaId>/B2CD/`.
  - Sans paramètre : JPEG d'origine.
  - `?width=W&height=W&fit=pad&quality=90&format=jpg` : JPEG redimensionné.
  - `format=rw` : WebP.

### Favoris : « Mes produits préférés »

- `GET /client/mes-produits-preferes` : un `.wishlist-list__container` par rayon. On y trouve :
  - le titre (`.wishlist-shelves__title`) et le lien `/ca-nXX` ;
  - pour les premiers rayons, les vignettes directement dans la page ;
  - pour les suivants, un `div.js-favoriteLazy[data-category-id=nXX]` chargé en différé.
- Rayon différé : `GET /wishlist/ajax/category/{nXX}?activeContexts=…&newFav=true`, avec les en-têtes
  `Accept: application/crest` et `X-Crest-Renderer: wishlist-renderer`. On obtient les mêmes
  vignettes que la recherche.
- `activeContexts` se construit depuis `GET /journey` : les contextes triés et séparés par une
  virgule ; chacun est `TYPE--{sellerId}__{CANAUX triés, séparés par __}`, ou `TYPE` seul s'il n'a
  pas de vendeur. Ex. : `GROCERY--{id}__PICK_UP,ONLINE,STORE--{id}__PICK_UP__SELF`.
- Compte sans favori (aucune commande passée, cas du compte `dev`, relevé le 27/11/2026) : la page
  fait toujours ~150 Ko, avec `.wishlist__content` (« L'option gain de temps ! … Ils s'ajoutent
  automatiquement au fur et à mesure de vos commandes. Commencer mes achats ») et **aucun**
  `.wishlist-list__container`. Ce marqueur positif distingue un compte sans favori d'une page dont la
  structure aurait changé.

Relevé du 02/12/2026 sur un compte avec commandes (lecture seule) et usage par l'intégration (0.6.0,
`ListsApi.frequent_products`, réglage « Mes produits préférés (automatique) ») :

- `main.wishlist__content` contient plusieurs `div.wishlist-list__container[role=list]`. Les vignettes de la page
  portent `data-list="frequent_products"` (même structure que la recherche : `data-id`,
  `data-current-offer-id`) ; d'autres `article` sans ce `data-list` peuvent apparaître : ignorés.
- Chaque autre catégorie : `<div class="js-favoriteLazy" data-category-id="n06">` (identifiants `n12`, `n1203`…).
- La chaîne des contextes est lue **telle quelle** sur la page, dans l'attribut `data-x-cms-active-contexts` d'un
  élément (inutile de la reconstruire depuis `/journey`), puis envoyée en **une** valeur `activeContexts`.
- Catégorie : sans `activeContexts` → **400** « Bad request » ; sans les en-têtes crest → balises `<fragment src=…>`
  non rendues (pas de nom de produit) : les trois en-têtes `Accept: application/crest`,
  `X-Crest-Renderer: wishlist-renderer`, `X-Requested-With: XMLHttpRequest` sont obligatoires.
- Ordre gardé par l'intégration : la page, puis chaque catégorie dans l'ordre de la page ; un produit vu deux fois
  garde sa première place. Une lecture complète coûte **1 + n requêtes** (une douzaine sur un compte réel) : relue
  toutes les 6 heures. Une catégorie en erreur fait échouer toute la lecture (les favoris d'avant sont gardés).
- Catégories présentes sans l'attribut des contextes → structure changée (`SchemaChanged`). Page sans
  `.wishlist__content` → idem. Compte sans commande → aucun produit, aucune requête de catégorie.

### Fidélité (Waaoh!)

| Route | En-têtes | Contenu |
|---|---|---|
| `GET /client/accueil/loyalty-infos` | crest `customer-renderer` | Cagnotte (`.t-myLoyalty__amount`), date « Ma cagnotte au … », n° de carte |
| `GET /loyalty/async/account/menu-inner?cacheBuster=<ts>` | crest `loyalty-renderer` | Cagnotte (version courte) |
| `GET /fidelite/accueil` | – | Échéance (« Jusqu'au … »), bons (`.vouchers-summary` : nombre à activer, économie possible), défis (`.challenges-card` : cagnotte défis, progression « n / m », date de fin) |

> La page fidélité contient aussi des actions (supprimer ou changer de carte) : l'intégration ne
> fait que lire.

### Panier brut

La réponse de `GET /cart` (`cart.items[].product`) contient pour chaque ligne :
`brand`, `eans`, `flags`, `flaps`, `images`, `name`, `purchasingStructure`, `references`
(types `CUG_ADR`, `CUG_ARF`, `CUG`, `REF_BO_ARF`, `REF_FO_ARF`, `CUI`), `sellingStructure`
(rayons, avec leurs noms) et `type`.

---

---

## 10. Connexion par adresse collée (« response_mode=fragment »), essai réel du 30/11/2026

Parcours de l'écran de configuration de l'intégration, sans mot de passe dans Home Assistant (compte `dev`, une
première fois en HTTP pur puis de bout en bout dans une instance HA de développement) :

1. Session HTTP **neuve** : `GET /auth/login/2F` → 302 vers
   `compte.auchan.fr/auth/realms/auchan.fr/protocol/openid-connect/auth?client_id=lark-crest&state=…&redirect_uri=https://www.auchan.fr/auth/login/2F?auth_callback=1&scope=openid&response_type=code`.
   On garde les cookies de cette session : le `state` est lié à son `connect.sid`.
2. On montre cette URL **avec `&response_mode=fragment` ajouté**. L'utilisateur l'ouvre dans son navigateur et se
   connecte (reCAPTCHA, code par e-mail éventuel, « Se souvenir de moi »). Déjà connecté (SSO Keycloak) : retour
   immédiat, sans captcha.
3. Keycloak renvoie vers `https://www.auchan.fr/…#state=…&session_state=…&code=…`. Le fragment n'est **jamais**
   envoyé au serveur : le site ne consomme pas le code.
4. L'utilisateur colle cette adresse ; on rejoue `GET /auth/login/2F?auth_callback=1&state=…&session_state=…&code=…`
   **avec la session du point 1** → 302 ; puis `GET /auth/user-info` → `authenticated: true`.

Constats :
- Le **code expire en moins de 75 s** (refusé à 75 s, retour `accessDenied=1`). Essai dans HA : adresse soumise
  12 s après la création du lien, entrée créée.
- Un `state` qui ne correspond pas à la session (autre lien, lien plus ancien) est refusé : il faut un nouveau lien.
- Un `error=` dans le retour (connexion refusée ou annulée) : refus, nouveau lien.
- À garder pour la suite : les cookies `www.auchan.fr` (`connect.sid`, `GCLB`, `datadome`) et le User-Agent. Le
  jeton de `/auth/user-info` dure ≈ 35 min ; `connect.sid` 24 h ; `GET /auth/force-refresh` renouvelle les deux.
  Sans entretien, la session meurt au bout de 24 h. Durée maximale côté Keycloak : inconnue.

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

> ⚠️ Pendant ce relevé, la sonde de `api.auchan.fr` avec la clé extraite a été **refusée par le système de permissions** de l'agent. Aucune route de `api.auchan.fr` n'a donc été appelée. Elles sont à observer **depuis le navigateur connecté** (mode capture du POC).

---

## 4. Catalogue par domaine

### 4.1 Authentification et session

| Méthode | Chemin | Paramètres | Connexion requise | Réponse | Usage | Statut |
|---|---|---|---|---|---|---|
| GET | `/auth/config` | – | non | `{"url":"https://compte.auchan.fr/auth","realm":"auchan.fr"}` | Config Keycloak | 🟢 |
| GET | `/auth/user-info` | – | non (renvoie `authenticated:false`) | `{"authenticated":false,"skipCheckSso":false}`, plus un `token` une fois connecté (supposé) | **Source du Bearer pour `api.auchan.fr`** | 🟢 / 🔐 |
| GET | `/auth/force-refresh` | – | oui | ? | Rafraîchit le token d'accès | 👁️ |
| GET | `/auth/login/{redirect}` (ex. `/auth/login/2F`) | – | non | 302 vers Keycloak `…/protocol/openid-connect/auth?client_id=lark-crest…` | Lance l'OIDC. Avec un cookie SSO Keycloak valide, reconnexion **silencieuse** probable | 🟢 |
| GET | `/auth/silent-check-sso` | – | – | HTML (iframe) | Vérification SSO silencieuse | 👁️ |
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

**Conclusion** : l'écriture groupée est acceptée, en ajout comme en retrait
(`config.CART_BATCH_UPDATE = True`). Le service panier envoie donc toute une synchro en un appel. Si
Auchan refuse le lot (`ApiError`), le service **relit le panier**, car un lot a pu passer en partie, puis
rejoue article par article pour isoler le fautif, en sautant les articles déjà à leur cible (jamais de
baisse). Non observé : la réponse d'Auchan à un lot qui mélange un article valide et un article refusé.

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
| GET | `/client/mes-produits-preferes` | **Produits favoris / habituels**, idéal pour apprendre « lait → produit » | 🟢 302 / 🔐 |
| GET | `/client/accueil`, `/client/panel`, `/customer/modal/address` | Compte | 👁️ |
| GET | `api.auchan.fr/checkout/v1/customer/addresses` | Adresses (`orderId`, `consignmentId` facultatifs) | 👁️ |
| GET | `/wishlist/ajax/configuration` | Config des listes (endpoints, messages) | 🟢 |
| GET | `/wishlist/modal/add-to-list?productId=` | Fenêtre « ajouter à une liste » | 👁️ |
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

Ouvrir le profil Playwright **connecté** et enregistrer les requêtes `www.auchan.fr` (hors `/xch`, `/asset*`, tracking) et `api.auchan.fr`. Pour chaque point, relever méthode, URL, en-têtes utiles, body et réponse :

1. **Le jeton.** `GET /auth/user-info` connecté : la réponse contient-elle un `token` ? Forme JWT et `exp` ? Durée de validité ? Effet de `GET /auth/force-refresh` ?
2. **Panier connecté.** Le site continue-t-il d'utiliser `www /cart` et `/cart/update`, ou passe-t-il à `api /checkout/v1/carts/mine` et `POST /checkout/v1/carts/{id}/items` ? Body exact de `items`. Le cookie `lark-cart` reste-t-il ? Comment le panier anonyme fusionne-t-il au login ?
3. **Le panier apparaît-il dans l'app du téléphone** après un ajout fait en HTTP pur ?
4. **Créneaux.** HTML de `/slot/days/21` connecté : structure de `window.G.slots`, noms des inputs radio, puis **body et réponse de `POST /slot/reserve`**. Cookie `lark-slot` / `lark-reservation` posé ? Durée de la réservation (le message « réservé pendant … ») ?
5. **Commande, jusqu'à la page de paiement exclue.** `/checkout/cart/next` puis `POST /checkout/v1/orders` (body). Ensuite `GET …/delivery/{cid}/slots` et `PUT …/slots/reservation`. **S'arrêter avant** `terms-of-services` et `payment/*`. Un reCAPTCHA apparaît-il (`/checkout/v1/configuration/recaptcha`) ?
6. **Historique.** Que charge `/client/mes-commandes` (HTML ou JSON) ? Détail `AROM-…`. Existe-t-il une route « remettre la commande au panier » (action de tracking `reorder_details` vue dans la config) ?
7. **Favoris.** `/client/mes-produits-preferes` : route JSON ou fragment, pagination ?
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

Toujours à établir : durée de vie réelle de la session Keycloak « Se souvenir de moi »
(rejouer `auchan refresh` à J+1, J+7…), routes de créneaux, commandes et favoris (`auchan capture`).

---

## 8. Routes capturées en navigation connectée (24/11/2026)

Deux captures (`auchan capture`), 436 requêtes, toutes en 200 ou 201, **aucun blocage DataDome**.
Jetons et clés étaient masqués dans les fichiers de capture. Rien de personnel n'est repris ici.

### Créneaux

| Besoin | Route | Effet de bord | Notes |
|---|---|---|---|
| **Prochain créneau** | `GET /fragment/slot?displayMode=JOURNEY_BUTTON&loading=false` | aucun | Fragment HTML (en-têtes crest), contient « Dès <jour> <heure> ». Idéal pour Home Assistant. ✅ codé (lecture seule) : `AccountApi.next_slot()`, `auchan slots` ; crest `slot-renderer`, seul `displayMode=JOURNEY_BUTTON` est envoyé ; le texte est lu dans `.slot-selector__status`. |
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
> Dans l'API du POC, tout ce qui crée un brouillon doit être une action explicite, jamais une lecture.

### Favoris, listes, compte, fidélité

| Besoin | Route | Format |
|---|---|---|
| Favoris (page) | `GET /client/mes-produits-preferes` | HTML |
| Favoris par rayon | `GET /wishlist/ajax/category/{nodeId}?activeContexts&newFav` (ex. `n10`, `n12`, `n13`) | Fragment HTML avec les mêmes vignettes produit que la recherche : `parse_search` réutilisable |
| Favoris (carrousels) | `GET /wishlist/fragment/carousel/cart`, `GET /wishlist/fragment/save-for-later` | Fragment HTML |
| Ajouter à une liste | `/wishlist/modal/add-to-list?productId=` (d'après `/wishlist/ajax/configuration`) | Modale HTML |
| Listes de courses | `GET /client/mes-listes-de-courses` | HTML |
| Compte | `GET /client/accueil` (+ `/current-order`, `/customer-infos`, `/loyalty-infos`), `GET /customer/async/orders/count`, `GET /customer/async/withdrawal` | HTML |
| Fidélité | `GET /fidelite/accueil`, `GET /loyalty/async/account/menu-inner`, `GET api…/checkout/v1/loyalty/cards`, `GET api…/checkout/v1/configuration/loyalty` | HTML / JSON |
| Coupons | `GET /coupon/config` → `api.auchan.fr/lark-coupon/coupons/v1` ; `GET /fragment/coupon/markup?productIdsCallOrigins` | JSON / HTML |
| Substitutions (rupture) | `GET api…/xsell/v0/substitutions/availability?productIds&activeContexts` | JSON |
| Rayons | pages `/…/ca-{id}`, pagination `GET /search-infinite?categoryId&page&shopContext…`, sous-rayons `GET /navigation/sub-levels?navigationNodeId` | HTML |

### Pas encore capturé

- **Historique des commandes** (`/client/mes-commandes`) : utile pour apprendre « lait → tel produit ».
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
  `.wishlist-list__container`. `parse_favorites_page` n'y lit une liste vide que sur ce marqueur
  positif, sans `.js-favoriteLazy` ni vignette produit ; tout autre cas sans rayon → `SchemaChanged`.

### Fidélité (Waaoh!)

| Route | En-têtes | Contenu |
|---|---|---|
| `GET /client/accueil/loyalty-infos` | crest `customer-renderer` | Cagnotte (`.t-myLoyalty__amount`), date « Ma cagnotte au … », n° de carte |
| `GET /loyalty/async/account/menu-inner?cacheBuster=<ts>` | crest `loyalty-renderer` | Cagnotte (version courte) |
| `GET /fidelite/accueil` | – | Échéance (« Jusqu'au … »), bons (`.vouchers-summary` : nombre à activer, économie possible), défis (`.challenges-card` : cagnotte défis, progression « n / m », date de fin) |

> La page fidélité contient aussi des actions (supprimer ou changer de carte) : le POC ne fait
> que lire.

### Panier brut

La réponse de `GET /cart` (`cart.items[].product`) contient pour chaque ligne :
`brand`, `eans`, `flags`, `flaps`, `images`, `name`, `purchasingStructure`, `references`
(types `CUG_ADR`, `CUG_ARF`, `CUG`, `REF_BO_ARF`, `REF_FO_ARF`, `CUI`), `sellingStructure`
(rayons, avec leurs noms) et `type`.

---

## 10. API locale (`auchan serve`)

L'API de ce dépôt, **au-dessus** des routes ci-dessus : FastAPI, `127.0.0.1:8765` par défaut (toute
autre adresse exige `--allow-lan`), un seul worker. Lancement, variables d'environnement et exemples
`curl` : voir le README. Schéma interactif : `GET /docs` et `GET /openapi.json` (publics, schéma
seulement).

- Préfixe `/v1`. `Authorization: Bearer <jeton>` exigé partout sauf `GET /v1/health` (jetons de
  `AUCHAN_API_TOKENS`, 32 caractères au moins, comparés à temps constant).
- Une seule requête à la fois vers Auchan : lectures et tâches passent par la même passerelle
  (`worker.py`) et le même verrou. Entre processus (CLI lancée à côté du serveur), chaque envoi prend
  aussi le verrou du profil `state/<profil>.lock` (`fcntl.flock`, `0600`), qui garde l'heure du dernier
  envoi : le délai de 0,8 à 1,5 s vaut pour tous les processus.
- Une lecture attend le verrou de la passerelle au plus 2 s (`READ_LOCK_TIMEOUT`) : au-delà (longue
  synchro), cache périmé (`stale: true`) ou `503 busy`. `GET /v1/health?check=1` n'attend pas : il
  renvoie l'état courant si le verrou est occupé.
- Montants en centimes. Corps reçus stricts : un champ inconnu → `422`.
- Journal d'accès : méthode, **gabarit** de route (`/v1/mappings/{label}`, `<inconnue>` hors route),
  statut ; jamais le chemin brut, la chaîne de requête ni l'adresse du client.

### Routes

| Méthode et chemin | Corps / paramètres | Réponse | Appels à Auchan |
|---|---|---|---|
| `GET /v1/health` | `?check=1` (facultatif) | 200 `{state, last_success}` ; `state` = `ok`, `waiting_human` ou `blocked` | aucun ; avec `check=1`, vérifie la session (au plus une fois par minute) |
| `GET /v1/products/search` | `q` (2 à 100 caractères) | 200 `{query, products[], stale, cached_at}` | `/recherche`, cache 10 min |
| `GET /v1/products/{ref}` | `ref` = `C` + chiffres | 200 fiche complète ; 404 si inconnue | `/pr-{ref}`, cache 1 h |
| `GET /v1/cart` | – | 200 `{cart_id, version, total_cents, lines[]}` | `/cart`, cache 1 min, vidé à la fin de chaque tâche d'écriture |
| `GET /v1/favorites` | – | 200 `{shelves[]}` | favoris + fragments, cache 1 h |
| `GET /v1/loyalty` | – | 200 cagnotte, bons, défis ; n° de carte masqué seulement | 2 pages, cache 1 h |
| `GET /v1/slots/next` | – | 200 `{slot: {text, starts_at} \| null}` | `/fragment/slot`, cache 15 min ; **lecture seule** |
| `PUT /v1/cart/items/{productId}` | `{offer_id, quantity, force?}` ; `quantity` = cible, 0 = retirer ; > 12 exige `force`, > 99 refusé même avec `force` (422 `limit_exceeded`) | **202** `{job_id, status}` + `Location` ; 422 si plafond | par la tâche : panier relu puis `/cart/update` |
| `POST /v1/cart/sync` | `{items: [{label, quantity?}]}` (1 à 100 articles, libellé ≤ 80 caractères) | **202** `{job_id, status}` + `Location` | par la tâche : panier lu une fois, un `/cart/update` groupé, puis au plus 10 recherches de candidats |
| `GET /v1/jobs/{id}` | – | 200 `{id, kind, status, result, error, created_at, updated_at, attempts}` ; 404 | aucun (SQLite) |
| `GET /v1/mappings` | – | 200 liste `{key, product_ref, product_id, offer_id, name, default_qty, unit_price_cents, stale}` | aucun |
| `PUT /v1/mappings/{label}` | un candidat tel quel (`product_ref?`, `product_id`, `offer_id`, `name`, `unit_price_cents?`, `source?`) + `default_qty` (1 à 12) | 200 la correspondance (clé = libellé normalisé) | aucun |
| `DELETE /v1/mappings/{label}` | – | 204 ; 404 si inconnue | aucun |

`PUT /cart/items` et `POST /cart/sync` acceptent l'en-tête `Idempotency-Key` (1 à 100 caractères) :
même clé et même corps → la même tâche ; autre corps → `409`. Clés et tâches terminées purgées après
7 jours.

**États d'une tâche** : `queued` → `running` → `done` | `needs_choice` (terminée, au moins un article
à choisir) | `blocked` (DataDome) | `failed`. Suivre la tâche jusqu'à l'un de ces quatre états
finaux. Session expirée : la passerelle passe en `waiting_human` (visible sur `/v1/health`) et la
tâche reste `queued` jusqu'à une session valide ; aucune tâche ne prend l'état `waiting_human`.
Erreur passagère (session refusée, réseau) : retour en `queued`, trois essais au plus, puis `failed`.
Arrêt du serveur en pleine tâche : plus aucun envoi, la tâche repasse `queued` sans consommer d'essai ;
au démarrage, une tâche restée `running` repasse aussi `queued`. Le champ `error` est un texte écrit
par nous (statut HTTP, chemin, code métier), jamais un extrait de réponse d'Auchan.

**Statuts d'un article de synchro** (`result.items[]` : `label`, `key`, `status`, `product_id`,
`name`, `before`, `after`, `reason`, `candidates`) : `updated`, `unchanged`, `needs_choice`
(3 à 5 candidats, favoris puis recherche ; au-delà de 10 articles à chercher, `candidates: []` et
`reason: "candidats_non_cherches"` ; une recherche en échec donne `candidates: []` sans faire échouer
la tâche), `refused` (plafond par ligne, montant maximal
`AUCHAN_MAX_CART_CENTS`, `prix_inconnu`), `unavailable` (refusé par Auchan ; correspondance gardée,
marquée `stale`). La synchro ne baisse jamais une quantité et ne retire jamais une ligne.

### Erreurs

Corps toujours `{"error": "<code>", "detail": "<texte>"}`, jamais le corps d'une réponse d'Auchan ni
une trace.

| HTTP | `error` | Cas |
|---|---|---|
| 401 | `unauthorized` | jeton absent ou faux |
| 404 | `not_found` | route, tâche, correspondance ou produit inconnu |
| 405 | `method_not_allowed` | méthode non prévue |
| 409 | `idempotency_conflict` | `Idempotency-Key` réutilisée avec un autre corps |
| 422 | `invalid` | entrée invalide (emplacement et message seulement, jamais la valeur reçue) |
| 422 | `limit_exceeded` | plafond de quantité par ligne : > 12 sans `force`, > 99 même avec `force` |
| 502 | `upstream` | erreur HTTP d'Auchan, page inattendue (`SchemaChanged`) |
| 503 | `waiting_human` | session expirée (`Retry-After: 300`) |
| 503 | `blocked` | blocage DataDome persistant (`Retry-After: 3600`) ; levé par `auchan unblock` (profil : `--profile` > `AUCHAN_API_PROFILE` > `default`) puis redémarrage ; d'ici là, les commandes réseau de la CLI refusent aussi de partir (code 3) |
| 503 | `network` | Auchan injoignable (`Retry-After: 30`) |
| 503 | `busy` | passerelle occupée plus de 2 s par une tâche (`Retry-After: 5`) |
| 500 | `internal` | erreur interne ; journal : type d'exception et gabarit de route, sans trace |

En `503`, les lectures servent le cache s'il existe, avec `stale: true`.

**Aucune route** de commande, de paiement, de checkout ni de réservation de créneau (vérifié par un
test sur les routes de l'application et sur `/openapi.json`).

### Essai réel (27/11/2026, compte `dev`)

`health` → `ok` ; `GET /docs` → 200 ; `GET /v1/cart` sans jeton → 401 ; recherche « lait » → 29
produits ; `PUT /cart/items` (lait ×1) → 202 puis `done` ; même `Idempotency-Key` → même tâche, autre
corps → 409 ; `sync` [« lait », « Pâtes »] → `needs_choice` (5 candidats chacun) ; `PUT /mappings/lait`
→ 200 ; `sync` [« Lait » ×2, « pâtes »] → `lait` `updated` 1 → 2, `pates` `needs_choice` ; `sync`
[« lait » ×2] → `unchanged`, tâche `done` ; retrait (`quantity: 0`) et `DELETE /mappings/lait` → panier
vide. Aucun 403 DataDome.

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

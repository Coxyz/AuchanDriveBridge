# Auchan Drive pour Home Assistant

Intégration Home Assistant **non officielle** pour Auchan Drive (auchan.fr) : ton panier sous forme de liste
modifiable, la cagnotte Waaoh!, le prochain créneau de retrait et l'état de la session. Depuis la version **0.2.0** :
le détail du panier avec la photo de chaque article, et deux actions pour chercher un produit et régler sa quantité
dans le panier (scripts, automatisations, cartes de dashboard). Depuis la version **0.3.0** : le lien avec ta liste
de courses de Home Assistant (tes articles passent au panier en un geste, **tes favoris Auchan d'abord**, et la liste se
vide quand tu as commandé sur le site). Depuis la version **0.4.0** : ajouter un article du panier à tes favoris
Auchan (action `ajouter_favori`, champ `favori` des lignes du panier). Depuis la version **0.6.0** : « Mes produits
préférés » d'Auchan (liste automatique, tirée de tes commandes) peut servir de favoris à la place d'une de tes listes.
Depuis la version **0.7.0** : la fiche d'un produit (action `detail` : photos, Nutri-Score, note, description,
caractéristiques, valeurs nutritionnelles), comme sur la page du produit d'auchan.fr.

> Projet personnel, **non affilié à Auchan**. Il lit les pages et les routes internes du site, qui peuvent changer
> sans prévenir. **L'intégration ne commande pas, ne paie pas, ne réserve aucun créneau et n'entre jamais dans le
> checkout.**

## Installation (HACS)

Prérequis : Home Assistant **2026.10** ou plus récent, et [HACS](https://hacs.xyz).

1. HACS → menu ⋮ → **Dépôts personnalisés**.
2. Dépôt : `https://github.com/Coxyz/AuchanDriveBridge`, type **Intégration**, puis **Ajouter**.
3. Cherche « Auchan Drive » dans HACS, **Télécharger**, puis redémarre Home Assistant.
4. **Paramètres → Appareils et services → Ajouter une intégration → Auchan Drive.**

Sans HACS : copie le dossier `custom_components/auchan_drive` dans le dossier `custom_components` de ta
configuration, puis redémarre.

## Connexion

Home Assistant ne garde jamais ton e-mail ni ton mot de passe : tu te connectes sur la vraie page d'Auchan, dans ton
navigateur, et tu rends à HA l'adresse de la page d'arrivée. Trois gestes :

1. **Ouvre le lien** affiché par l'écran de configuration (page de connexion d'Auchan).
2. **Connecte-toi** (captcha, et parfois un code reçu par e-mail). Coche **« Se souvenir de moi »**.
3. Tu arrives sur une page www.auchan.fr : **copie son adresse complète** (barre d'adresse) et **colle-la** dans
   l'écran de configuration.

**Fais-le dans la minute** : l'adresse porte un code de connexion qui expire en moins de 75 secondes. Si le code a
expiré, l'écran le dit et propose aussitôt un nouveau lien : comme tu es déjà connecté dans ton navigateur, il
t'amène directement sur la page d'arrivée, sans captcha ; recopie la nouvelle adresse.

Le compte doit avoir un drive choisi sur auchan.fr (sinon, ni prix ni panier).

Ce que l'intégration garde : les cookies de la session www.auchan.fr, le User-Agent utilisé et un pseudonyme
du compte (empreinte SHA-256 tronquée de son identifiant, pour refuser un même compte ajouté deux fois). Ni e-mail, ni nom, ni adresse, ni n° de carte.

## Entités

Un appareil `Auchan Drive <nom du drive>` par compte.

| Entité | Contenu | Mise à jour |
|---|---|---|
| `todo` **Panier Auchan** | Une ligne du panier = un élément « <produit> ×<quantité> » ; description : marque et prix unitaire, et « ⚠ 2/4 » quand Auchan n'en garde que 2 sur 4 (stock limité) | toutes les 10 min, et juste après chaque modification |
| `sensor` **Total du panier** | Montant du panier, en € | avec le panier |
| `sensor` **Articles dans le panier** | Nombre d'articles (somme des quantités de toutes les lignes) ; attribut `lignes` : le détail du panier (voir plus bas) | avec le panier |
| `sensor` **Cagnotte** | Cagnotte Waaoh!, en € ; attributs : date du solde, expiration, bons à activer. `inconnu` sans carte de fidélité | toutes les 6 h |
| `sensor` **Prochain créneau** | Texte d'Auchan, par exemple « Dès Lundi 30 novembre 20:00 » ; vide s'il n'y en a pas | toutes les 30 min |
| `sensor` **Correspondances de la liste de courses** | Pour chaque article de ta liste de courses, les produits Auchan proposés (voir « Liste de courses et favoris »). `inconnu` sans liste de courses réglée | à chaque changement de la liste, du panier ou des favoris |
| `binary_sensor` **Session Auchan** | Connecté ou non (catégorie diagnostic) | avec le panier |

La session est entretenue toute seule : toutes les 30 min, juste avant la lecture du panier, l'intégration
renouvelle le jeton d'accès s'il expire dans moins de 40 min (`/auth/force-refresh`) — le jeton durant environ 35 min,
c'est à chaque entretien — et enregistre les cookies renouvelés. Si Auchan refuse quand même une lecture (jeton
expiré entre deux entretiens), l'intégration renouvelle la session une fois et relit, avant de demander une nouvelle
connexion.

### Modifier le panier depuis la liste

- **Changer la quantité** : renomme l'élément en changeant seulement le nombre après « × » (« … ×3 »). « ×0 »
  retire l'article. Au-delà de **12** par article, la modification est refusée.
- **Cocher** ou **supprimer** un élément : retire l'article du panier.
- **Ajouter** un article depuis la liste n'est pas encore possible : utilise les actions ci-dessous.

Chaque modification relit le panier chez Auchan juste avant d'écrire, et la liste montre aussitôt le panier
renvoyé par l'écriture.

### Détail du panier : attribut `lignes`

Le capteur **Articles dans le panier** porte l'attribut `lignes`, une ligne par article, dans l'ordre du panier :

| Champ | Contenu |
|---|---|
| `line_id`, `product_id`, `offer_id` | Identifiants d'Auchan (`product_id` et `offer_id` servent à `regler_quantite`) |
| `nom`, `marque` | Textes du produit (`marque` peut être vide) |
| `conditionnement` | Toujours vide pour l'instant : le panier d'Auchan ne le donne pas (la recherche, elle, le donne) |
| `quantite` | Quantité demandée |
| `quantite_disponible` | Quantité qu'Auchan garde : inférieure à `quantite` quand le stock est limité |
| `prix_unitaire`, `prix_total` | Prix d'un article (avant remises) et de la ligne (remises et bons déduits), en € (nombres) |
| `image` | URL de la photo sur le CDN public d'Auchan, en vignette (`?width=160&format=jpg`) ; vide sans photo |
| `favori` | `true` si le produit est dans ta liste Auchan de favoris (dernière lecture) ; `false` sans liste de favoris réglée ou tant qu'elle n'a pas été lue. Recalculé sans requête quand les favoris changent |

Cet attribut n'est **pas enregistré** dans l'historique (exclu de l'enregistreur) : il change à chaque relecture.

Le même capteur porte aussi `ajout_favori` (non enregistré) : `true` quand une **liste du compte** sert de favoris,
donc quand `ajouter_favori` est possible ; `false` sans réglage ou avec « Mes produits préférés ». Une carte peut s'en
servir pour cacher son bouton « ☆ ».

## Liste de courses et favoris

Tu notes tes courses dans une liste de Home Assistant (une entité `todo` : liste de courses, Google Keep, liste
locale…) ; l'intégration propose pour chaque article les **produits de ta liste de favoris Auchan** qui lui
correspondent, l'envoie au panier en un geste, **coche** l'article tant que le produit est au panier, et **vide** la
liste quand tu as commandé sur le site. Tout ce qui suit est inactif tant qu'aucune liste de courses n'est réglée.

### Réglages

**Paramètres → Appareils et services → Auchan Drive → Configurer** :

| Réglage | Rôle |
|---|---|
| **Liste de courses** | L'entité `todo` où tu notes tes courses. Facultative : sans elle, rien de cette section n'est actif. Vide le champ pour la retirer. Elle doit savoir **supprimer et modifier** ses articles (sinon elle est refusée). |
| **Source des favoris** | **« Mes produits préférés » (automatique)**, en tête du choix : la liste qu'Auchan tient seul d'après tes commandes (page « Mes produits préférés » du site) ; ou **une des listes de ton compte** Auchan (page « Mes listes de courses »). Jamais les deux à la fois. « Favoris » proposée au premier réglage si elle existe. En mode automatique, l'ajout aux favoris (`ajouter_favori`) n'existe pas. |
| **Envoyer les nouveaux articles automatiquement** | Désactivé par défaut. Envoie au panier les nouveaux articles de la liste qui n'ont qu'un produit possible (voir « Envoi automatique »). |

Les réglages sont lus à l'ouverture du formulaire (une requête vers Auchan pour lister tes listes) ; l'entrée se
recharge ensuite d'elle-même. Les favoris d'une liste du compte sont relus toutes les heures ; « Mes produits
préférés » toutes les 6 heures (elle ne change qu'avec tes commandes, et sa lecture demande une requête par rayon).

### Capteur « Correspondances de la liste de courses »

Son état est le nombre d'articles suivis ; l'attribut `articles` (non enregistré dans l'historique) donne, pour chaque
article **à faire** de la liste, ou lié à un produit, une entrée :

```yaml
articles:
  - uid: "…"                  # identifiant de l'article dans la liste todo
    libelle: "Du pain"
    etat: favori              # panier | favori | choix | aucun
    produits:                 # mêmes champs que les produits de `rechercher`, plus `favori`
      - product_id: "…"
        offer_id: "…"
        nom: "Baguette"
        favori: true
        # …
```

| `etat` | Sens | Que faire |
|---|---|---|
| `panier` | L'article est lié à un produit qui est dans le panier | Rien : l'article est coché |
| `favori` | Un seul produit possible : un seul favori disponible correspond, ou aucun favori et le produit choisi la dernière fois pour ce libellé. **`produits[0]` est le produit qu'`envoyer` enverra** | `auchan_drive.envoyer` avec `uid` seul |
| `choix` | Au moins deux produits possibles : plusieurs favoris disponibles correspondent, ou un favori et un produit différent choisi la dernière fois (en tête de `produits`) | Choisir un produit de `produits`, puis `envoyer` avec `uid`, `product_id`, `offer_id` |
| `aucun` | Aucun favori ne correspond | Chercher avec `rechercher`, puis `envoyer` avec le produit choisi |

La correspondance compare les mots du libellé (articles « du, de la, le… » et nombre en tête ignorés ; accents,
majuscules et pluriel simple sans effet) au nom et à la marque des favoris : tous les mots du libellé doivent s'y
trouver. Quand tu as déjà envoyé un produit pour un libellé, l'intégration s'en **souvient** : il passe en tête la fois
suivante, même s'il n'est pas dans tes favoris (un souvenir hors favoris est présenté comme **disponible**, faute de
mieux : l'écriture au panier dira si ce n'est plus le cas). Il n'est envoyé directement que s'il est le seul produit
possible ; si un favori différent correspond aussi, c'est un `choix`. Le souvenir est **gardé** si le produit a été
commandé ou est encore au panier, et **oublié** quand le produit sort du panier sans commande (l'article redevient
à faire). Le capteur est recalculé sans requête vers Auchan quand la
liste, le panier ou les favoris changent.

### Suivi du panier

Le lien entre un article et son produit (retenu par `envoyer`) pilote la coche :

- le produit est au panier : l'article est **coché** ;
- le produit sort du panier (− sur le site, retrait, rupture) : l'article **redevient à faire**, mais seulement si
  c'est l'intégration qui l'avait coché, et le produit n'est plus associé à ce libellé (souvenir oublié). Un article
  **coché à la main n'est jamais décoché** ;
- un article supprimé de la liste est oublié.

### Commande passée sur le site

Quand le panier **se vide en dehors de Home Assistant** (tu as commandé sur le site ou dans l'appli), l'intégration lit
ton historique de commandes (une requête). Une commande **nouvelle** (jamais vue), **non annulée** et datée entre **la
veille du dernier jour où le panier a été vu non vide** et aujourd'hui **supprime les articles cochés de la liste**
(sauf ceux dont le produit est encore au panier). Sinon (panier vidé à la main), elle attend une heure, relit
l'historique à chaque mise à jour du panier, puis **décoche** les articles qu'elle avait cochés. Si la liste ou
l'historique est illisible, ou si la liste refuse la suppression, elle réessaie pendant 24 h au plus, puis laisse tout
coché : rien n'est supprimé sans commande reconnue. Une commande « Annulée » ne déclenche rien. Vider le panier par
`regler_quantite` ou par la liste « Panier Auchan » ne compte pas comme une commande.

L'état du dernier panier vu (vide ou non) est gardé sur le disque : une commande passée pendant une session perdue, un
redémarrage ou un rechargement est reconnue au retour. Si tu commandes puis commences un nouveau panier avant la
lecture suivante (10 min), un produit coché par l'intégration qui sort du panier fait lire l'historique une fois : la
commande est reconnue de la même façon, et les articles du nouveau panier restent cochés.

L'intégration ne passe jamais la commande : elle ne fait que constater qu'elle existe.

### Envoi automatique

Avec le réglage **Envoyer les nouveaux articles automatiquement**, un article **ajouté** à la liste de courses (à la
main, à la voix par un assistant, par une synchronisation…) part tout seul au panier **s'il n'a qu'un produit
possible** (état `favori` du capteur), exactement comme `auchan_drive.envoyer` avec `uid` seul : quantité
`max(actuelle, 1)`, lien, souvenir, article coché. Un article à plusieurs produits (`choix`) ou sans produit (`aucun`)
n'est pas touché : il garde ses boutons habituels.

- À l'activation (ou si la liste de courses réglée change), les articles **déjà présents** forment la base : ils ne
  sont **jamais** envoyés. Seuls les articles à faire apparus ensuite comptent, y compris ceux ajoutés pendant un arrêt
  de Home Assistant (traités au chargement). La base est gardée sur le disque ; désactiver le réglage l'oublie.
- Chaque nouvel article est traité **une seule fois** : un article en `choix` ou `aucun` à son arrivée n'est jamais
  envoyé plus tard, même s'il n'a plus qu'un produit possible ensuite.
- Rien n'est envoyé (et rien n'est marqué vu, ce sera réessayé au changement suivant de la liste) si Auchan bloque
  les requêtes, si la session est perdue ou si les favoris n'ont pas encore pu être lus.
- **Plus de 5 nouveaux articles d'un coup** (synchronisation, import : une dictée n'en ajoute qu'un ou deux) :
  **aucun** n'est envoyé ; ils sont marqués vus et l'événement porte `resultat: ignore`.
- Un article qui revient avec un **nouvel identifiant** (liste resynchronisée) n'est pas un ajout : si son libellé est
  celui d'un article à faire déjà présent au passage précédent, il est reconnu et rien n'est envoyé. Un article au même
  libellé qu'un article coché ou retiré auparavant est, lui, bien traité comme nouveau.
- Un envoi refusé (produit indisponible, erreur d'Auchan) est journalisé ; l'article reste à faire et n'est pas renvoyé.

Pour chaque nouvel article traité, l'événement **`auchan_drive_envoi_auto`** est émis (sans aucune donnée du compte),
pour tes automatisations :

```yaml
event_type: auchan_drive_envoi_auto
data:
  uid: "…"            # identifiant de l'article dans la liste todo
  libelle: "Du pain"
  resultat: envoye    # envoye | choix | aucun | echec | ignore
```

### Exemples

Carte native de Home Assistant (le point sur chaque article) ; remplace l'entité par celle de ton drive :

```yaml
type: markdown
content: >-
  {% for a in state_attr('sensor.auchan_drive_mon_drive_correspondances_de_la_liste_de_courses', 'articles') or [] %}
  - {{ a.libelle }} : {{ a.etat }}{% if a.produits %} ({{ a.produits[0].nom }}){% endif %}
  {% endfor %}
```

Script à lancer **à la main** (bouton d'une carte, par exemple) : envoie au panier chaque article qui a un favori sûr.

> ⚠ Ne le lance pas depuis une automatisation déclenchée par la liste ou le capteur : chaque article ajouté à la liste
> (par toi ou par quelqu'un qui la partage) partirait tout seul au panier, sans que tu aies vu le produit choisi. Pour
> un envoi automatique, utilise plutôt le réglage « Envoyer les nouveaux articles automatiquement » (garde-fous
> ci-dessus).

```yaml
script:
  envoyer_les_favoris_surs:
    alias: Envoyer les favoris sûrs au panier Auchan
    sequence:
      - repeat:
          for_each: >-
            {{ (state_attr('sensor.auchan_drive_mon_drive_correspondances_de_la_liste_de_courses', 'articles') or [])
               | selectattr('etat', 'eq', 'favori') | list }}
          sequence:
            - action: auchan_drive.envoyer
              data:
                uid: "{{ repeat.item.uid }}"
```

## Actions

Les actions visent le compte configuré. S'il y en a plusieurs, précise lequel avec `config_entry_id`.
Elles respectent les mêmes règles que le reste de l'intégration (une requête à la fois, rythme humain) et refusent
de partir si la session est perdue (une nouvelle connexion est alors demandée) ou si DataDome a bloqué l'intégration.

### `auchan_drive.rechercher`

| Champ | Contenu |
|---|---|
| `texte` | Ce que tu taperais dans la recherche d'auchan.fr, de 2 à 100 caractères |
| `config_entry_id` | Facultatif |

L'action ne renvoie qu'une **réponse** (`response_variable` dans un script, ou « Réponse » dans les outils de
développement) : les **10 premiers produits** du drive, indisponibles compris.

```yaml
produits:
  - product_id: "…"        # à passer à regler_quantite
    offer_id: "…"          # idem
    reference: "C1815434"
    nom: "Lait demi-écrémé"
    marque: "…"
    conditionnement: "1 l"
    prix: 1.14             # prix d'un article, en € (nombre)
    prix_mesure: "1,14€ / l" # prix au kilo ou au litre, texte tel qu'affiché par Auchan
    disponible: true       # false : indisponible dans ce drive, ou sans offre (offer_id vide)
    image: "https://cdn.auchan.fr/media/…?width=160&format=jpg"
    favori: false          # true : produit de ta liste Auchan de favoris
```

Quand une liste de favoris est réglée, **les favoris qui correspondent au texte passent en tête** (`favori: true`),
suivis des résultats du site sans doublon, toujours 10 au plus ; les favoris viennent de la dernière lecture (pas de
requête de plus, le cache ne les fige pas). Sans liste de favoris, `favori` vaut toujours `false`.

`prix` est un nombre (le prix de l'article) ; `prix_mesure` est un texte (le prix au kilo ou au litre). Chaque
champ peut être vide si Auchan ne le donne pas. Une même recherche (casse, accents et espaces ignorés) est servie
**depuis un cache de 10 minutes**, sans nouvelle requête vers Auchan. Au plus **6 recherches par minute** partent
vers Auchan (le cache ne compte pas) : au-delà, l'action est refusée sans requête (« Trop de recherches »).

### `auchan_drive.detail`

| Champ | Contenu |
|---|---|
| `product_id` | Celui d'une ligne de `lignes` ou d'un résultat de `rechercher` |
| `reference` | Facultatif : le champ `reference` d'un résultat de `rechercher` (« C1163407 ») ; sans lui, une requête de plus le cherche (cas d'une ligne du panier) |
| `config_entry_id` | Facultatif |

Renvoie (réponse seule) la **fiche du produit**, comme la page produit d'auchan.fr. Catalogue public seulement : rien
du compte n'y figure.

```yaml
product_id: "…"
reference: "C1163407"
nom: "Filets de poulet blanc"
marque: "PRIX BAS"
conditionnement: "600g"
prix: 6.89                 # en € (nombre)
prix_mesure: "11,48€ / kg" # texte tel qu'affiché
images:                    # grandes images du CDN public (600 px de large)
  - "https://cdn.auchan.fr/media/…/B2CD/?width=600&format=jpg"
nutriscore: "A"            # « A » à « E », ou vide
note: 3.8                  # note moyenne sur 5, ou vide
avis: 297                  # nombre d'avis, ou vide
description: "…"
sections:                  # caractéristiques (sans « Contact » ni « Valeurs nutritionnelles »)
  - titre: "Informations pratiques"
    lignes:
      - libelle: "Mode d'emploi"   # vide pour une valeur seule (« Ingrédients »)
        valeur: "A CONSOMMER CUIT A CŒUR"
nutrition:                 # ou vide
  base: "100 g"
  lignes:
    - nom: "Protéines"
      valeur: "22,8 g"
ean: "3254566469376"
url: "https://www.auchan.fr/…/pr-C1163407"
```

Chaque champ peut être vide si la page ne le donne pas. La fiche d'un produit est servie **depuis un cache d'une
heure** (50 fiches au plus), sans nouvelle requête. Un produit inconnu du site est refusé (« Produit introuvable »).

### `auchan_drive.regler_quantite`

| Champ | Contenu |
|---|---|
| `product_id`, `offer_id` | Ceux d'un résultat de `rechercher` ou d'une ligne de `lignes` |
| `quantite` | Quantité **visée** pour ce produit, de 0 à 12 ; `0` le retire du panier |
| `quantite_actuelle` | Facultatif, de 0 à 99 : la quantité que tu crois au panier (`0` si le produit n'y est pas) |
| `config_entry_id` | Facultatif |

La quantité est une cible, pas un ajout : `quantite: 2` donne 2 articles dans le panier, qu'il y en ait eu 0 ou 5.
Le panier est relu juste avant d'écrire ; à la fin de l'action, la liste et les capteurs montrent le panier écrit.

Une cible calculée depuis `lignes` (« la quantité actuelle + 1 ») peut dater : le panier a pu changer dans l'appli
entre-temps. Passe alors `quantite_actuelle` : si le panier relu en a une autre, **rien n'est écrit**, l'action
échoue avec « Le panier a changé ailleurs » et le panier est relu. La quantité comparée est la plus grande de
`quantite` et `quantite_disponible` de la ligne.

### `auchan_drive.envoyer`

| Champ | Contenu |
|---|---|
| `uid` | Identifiant de l'article de la liste de courses (champ `uid` de l'attribut `articles`) |
| `product_id`, `offer_id` | Produit choisi, ensemble (ceux d'un résultat de `rechercher`) ; facultatifs : sans eux, le produit déjà lié s'il est au panier, ou le favori proposé (`etat: favori`, `produits[0]`) ; autrement (`choix`, `aucun`) l'action est refusée sans requête (« Aucun produit sûr pour cet article ») |
| `config_entry_id` | Facultatif |

L'action met le produit au panier avec la quantité **`max(actuelle, 1)`** (un produit déjà au panier garde sa quantité,
aucun doublon), **retient le lien** article ↔ produit (c'est lui qui coche et décoche ensuite) et le **souvenir** pour ce
libellé, puis **coche l'article**. Elle est refusée sans requête si la liste de courses n'est pas réglée ou illisible,
ou si l'article n'est plus dans la liste.

### `auchan_drive.ajouter_favori`

| Champ | Contenu |
|---|---|
| `product_id` | Celui d'une ligne de `lignes` (ou d'un résultat de `rechercher`) |
| `config_entry_id` | Facultatif |

Ajoute le produit à **ta liste Auchan de favoris** (celle des réglages), puis relit les favoris : le champ `favori` des
lignes du panier et la recherche le montrent aussitôt. Un produit **déjà** dans les favoris n'envoie rien (succès sans
requête). Sans liste de favoris réglée, ou avec « Mes produits préférés » (qu'Auchan tient seul), l'action est refusée
sans requête. Pratique pour un bouton « ☆ » sur la photo d'un article du panier, affiché quand `favori` vaut `false`
et `ajout_favori` vaut `true` :

```yaml
action: auchan_drive.ajouter_favori
data:
  product_id: "{{ ligne.product_id }}"
```

> L'ajout reprend le formulaire « Ajouter à une liste » du site ; il n'a pas encore été essayé sur un vrai compte.

### Exemple : chercher un produit et l'ajouter

Ce script cherche un texte, prend le premier produit disponible et ajoute **un** article (en partant de la quantité
déjà au panier, qu'il passe dans `quantite_actuelle`). Il ne touche pas à une ligne déjà à 12 ou plus :

```yaml
script:
  ajouter_au_panier_auchan:
    alias: Ajouter au panier Auchan
    fields:
      texte:
        example: lait demi-écrémé
    sequence:
      - action: auchan_drive.rechercher
        data:
          texte: "{{ texte }}"
        response_variable: resultat
      - variables:
          produit: >-
            {{ resultat.produits | selectattr('disponible') | selectattr('offer_id')
               | first | default(none) }}
          lignes: "{{ state_attr('sensor.auchan_drive_mon_drive_articles_dans_le_panier', 'lignes') or [] }}"
      - condition: template
        value_template: "{{ produit is not none }}"
      - variables:
          ligne: >-
            {{ lignes | selectattr('product_id', 'eq', produit.product_id) | first | default(none) }}
          deja: >-
            {{ [ligne.quantite, ligne.quantite_disponible] | max if ligne is not none else 0 }}
      - condition: template
        value_template: "{{ deja < 12 }}"  # jamais baisser une ligne montée au-delà de 12 dans l'appli
      - action: auchan_drive.regler_quantite
        data:
          product_id: "{{ produit.product_id }}"
          offer_id: "{{ produit.offer_id }}"
          quantite: "{{ deja + 1 }}"
          quantite_actuelle: "{{ deja }}"  # panier changé entre-temps : rien n'est écrit
```

Remplace `sensor.auchan_drive_mon_drive_articles_dans_le_panier` par l'entité de ton drive. Prendre le premier
résultat sans le regarder peut choisir le mauvais produit : pour un usage courant, montre les résultats et laisse
choisir (carte de dashboard, notification).

## Limites

- **Non officiel** : si Auchan change son site, une lecture peut échouer jusqu'à une mise à jour de l'intégration.
- **Aucune commande** : pas de validation de panier, de paiement ni de réservation de créneau.
- **Liste de courses** : un renommage d'article qui ne change pas le nombre d'articles à faire n'est vu qu'au
  prochain rafraîchissement (panier, toutes les 10 min) ; une commande passée pendant que Home Assistant est arrêté est
  absorbée au chargement suivant (rien n'est supprimé de la liste pour elle). Une liste Google Keep peut aussi tarder à
  refléter un changement (synchronisation de Google).
- **Rythme humain** : une seule requête à la fois vers Auchan, 0,8 à 1,5 s entre deux requêtes, et des intervalles
  de rafraîchissement longs.
- **Anti-robots (DataDome)** : auchan.fr est protégé. L'intégration ne cherche jamais à le contourner (voir
  ci-dessous).
- Les conditions d'utilisation d'Auchan interdisent l'extraction automatisée à des fins commerciales : usage
  personnel, sur ton propre compte.

## Dépannage

**Session expirée.** Si Auchan ne reconnaît plus la session (et que son renouvellement échoue), Home Assistant
demande une nouvelle connexion (notification, et l'entrée signalée dans **Paramètres → Appareils et services**) :
refais les trois gestes de connexion avec le **même
compte** (un autre compte est refusé). La durée de vie maximale de la session « Se souvenir de moi » n'est pas
encore connue.

**Blocage DataDome.** Si Auchan bloque les requêtes de Home Assistant, l'intégration **arrête toute interrogation**
(même après un redémarrage) et un problème apparaît dans **Paramètres → Réparations** : ouvre auchan.fr dans ton
navigateur, puis ouvre le problème « Auchan Drive » et clique sur **Valider** pour relancer l'intégration.

**Diagnostics.** Le fichier de diagnostics de l'intégration (menu ⋮ de l'entrée) ne contient ni cookie, ni donnée
du compte ; il dit seulement d'où viennent les favoris (`source_favoris` : `automatique`, `liste` ou vide).

## Développement

```bash
uv sync                  # Python 3.14, Home Assistant 2026.10.4 de test
uv run pytest -q         # fixtures anonymisées (tests/fixtures/), aucun appel réseau
uv run ruff check .
uv run ruff format --check .
```

Le dossier de l'intégration contient un cœur sans dépendance à Home Assistant (`core/` : transport HTTP, connexion,
panier, recherche, listes, historique des commandes, correspondance, fidélité, créneau). Les routes du site utilisées sont décrites dans [docs/API.md](docs/API.md).

Le logo de l'intégration est dans `custom_components/auchan_drive/brand/` (affiché par Home Assistant, sans passer par
le dépôt `brands`).

## Licence

MIT.

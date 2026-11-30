# Auchan Drive pour Home Assistant

Intégration Home Assistant **non officielle** pour Auchan Drive (auchan.fr) : ton panier sous forme de liste
modifiable, la cagnotte Waaoh!, le prochain créneau de retrait et l'état de la session. Depuis la version **0.2.0** :
le détail du panier avec la photo de chaque article, et deux actions pour chercher un produit et régler sa quantité
dans le panier (scripts, automatisations, cartes de dashboard).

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

Cet attribut n'est **pas enregistré** dans l'historique (exclu de l'enregistreur) : il change à chaque relecture.

## Actions

Les deux actions visent le compte configuré. S'il y en a plusieurs, précise lequel avec `config_entry_id`.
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
```

`prix` est un nombre (le prix de l'article) ; `prix_mesure` est un texte (le prix au kilo ou au litre). Chaque
champ peut être vide si Auchan ne le donne pas. Une même recherche (casse, accents et espaces ignorés) est servie
**depuis un cache de 10 minutes**, sans nouvelle requête vers Auchan. Au plus **6 recherches par minute** partent
vers Auchan (le cache ne compte pas) : au-delà, l'action est refusée sans requête (« Trop de recherches »).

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
du compte.

## Développement

```bash
uv sync                  # Python 3.14, Home Assistant 2026.10.4 de test
uv run pytest -q         # fixtures anonymisées (tests/fixtures/), aucun appel réseau
uv run ruff check .
uv run ruff format --check .
```

Le dossier de l'intégration contient un cœur sans dépendance à Home Assistant (`core/` : transport HTTP, connexion,
panier, recherche, fidélité, créneau). Les routes du site utilisées sont décrites dans [docs/API.md](docs/API.md).

## Licence

MIT.

# Auchan Drive pour Home Assistant

Intégration Home Assistant **non officielle** pour Auchan Drive (auchan.fr) : ton panier sous forme de liste
modifiable, la cagnotte Waaoh!, le prochain créneau de retrait et l'état de la session.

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
| `sensor` **Articles dans le panier** | Nombre d'articles (somme des quantités de toutes les lignes) | avec le panier |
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
- **Ajouter** un article depuis la liste n'est pas encore possible.

Après chaque modification, le panier est relu chez Auchan avant la fin de l'action : la liste montre
aussitôt le panier réel.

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
panier, fidélité, créneau). Les routes du site utilisées sont décrites dans [docs/API.md](docs/API.md).

## Licence

MIT.

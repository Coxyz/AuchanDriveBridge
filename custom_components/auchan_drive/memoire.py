"""Mémoire de l'entrée (stockage HA `.storage/auchan_drive.<entry_id>`, jamais versionné) : liens, souvenirs, commandes.

- `liens` : uid d'un article de la liste de courses → `{product_id, offer_id, libelle, coche_par_nous}` ;
- `souvenirs` : libellé normalisé (`matching.normalize_label`) → produit choisi la dernière fois
  `{product_id, offer_id, nom, marque, image}` (`image` : vignette, telle que montrée) ; oublié par le suivi quand le
  produit sort du panier hors commande ;
- `commandes_vues` : identifiants des commandes déjà vues (`AROM-…`), None tant que la base n'a pas été lue ;
- `attente_commande` : début (epoch) de l'attente d'une commande après un panier vidé hors HA, sinon None ;
- `debut_fenetre` : premier jour (ISO, heure locale) où la commande attendue a pu être passée, avec l'attente ;
- `dernier_panier_non_vide` : dernier jour (ISO, heure locale) où le panier a été vu non vide ; None si le dernier
  panier vu était vide. Écrit seulement quand le panier passe de vide à non vide (ou l'inverse), ou change de jour :
  il survit à une session perdue, un redémarrage ou un rechargement ;
- `liste_suivie` : entité `todo` de la liste de courses suivie au dernier chargement (l'attente d'une commande n'est
  posée au chargement que pour la même liste) ;
- `articles_vus` : uid des articles de la liste de courses déjà vus par l'envoi automatique (option `envoi_auto`) →
  libellé normalisé (vide s'il est inconnu : ancienne forme, une liste d'uid), None sans base (option désactivée) ;
  `liste_articles_vus` : la liste de courses de cette base (autre liste → nouvelle base, rien d'envoyé) ;
  `libelles_precedents` : libellés normalisés des articles à faire au passage précédent (un uid inconnu dont le
  libellé y figure est le même article ré-identifié, pas un nouvel article), None tant qu'aucun passage ne les a notés.

Écrite par l'action `envoyer` et le suivi du panier (`suivi.py`) : `async_save()` (différé d'une seconde) puis
`async_notifier()`. Une fois écrite au déchargement, la mémoire est fermée : l'ancienne instance n'écrit plus rien.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from homeassistant.core import callback
from homeassistant.helpers.storage import Store

from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

VERSION = 1
# Écritures regroupées : plusieurs changements rapprochés (envoi puis suivi du panier) = une écriture sur disque.
DELAI_D_ECRITURE = 1.0


def cle_de_stockage(entry_id: str) -> str:
    return f"{DOMAIN}.{entry_id}"


def table_des_vus(valeur: Any) -> dict[str, str] | None:
    """`articles_vus` lu du disque : table uid → libellé normalisé ; ancienne forme (liste d'uid) → libellés inconnus
    (vides) ; autre chose → None (pas de base)."""
    if isinstance(valeur, dict):
        return {str(uid): libelle if isinstance(libelle, str) else "" for uid, libelle in valeur.items()}
    if isinstance(valeur, list):
        return {str(uid): "" for uid in valeur}
    return None


class Memoire:
    """Mémoire d'une entrée ; les auditeurs (`async_add_listener`) sont prévenus par `async_notifier()`."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, VERSION, cle_de_stockage(entry_id))
        self._auditeurs: list[Callable[[], None]] = []
        self.liens: dict[str, dict[str, Any]] = {}
        self.souvenirs: dict[str, dict[str, Any]] = {}
        self.commandes_vues: list[str] | None = None
        self.attente_commande: float | None = None
        self.debut_fenetre: str | None = None
        self.dernier_panier_non_vide: str | None = None
        self.liste_suivie: str | None = None
        self.articles_vus: dict[str, str] | None = None
        self.liste_articles_vus: str | None = None
        self.libelles_precedents: list[str] | None = None
        self._modifiee = False
        self._fermee = False

    async def async_load(self) -> None:
        """Lit le stockage ; absent ou mal formé → mémoire vide (rien n'y est indispensable)."""
        donnees = await self._store.async_load()
        if not isinstance(donnees, dict):
            return
        if isinstance(liens := donnees.get("liens"), dict):
            self.liens = liens
        if isinstance(souvenirs := donnees.get("souvenirs"), dict):
            self.souvenirs = souvenirs
        if isinstance(vues := donnees.get("commandes_vues"), list):
            self.commandes_vues = vues
        if isinstance(attente := donnees.get("attente_commande"), int | float):
            self.attente_commande = float(attente)
        if isinstance(debut := donnees.get("debut_fenetre"), str):
            self.debut_fenetre = debut
        if isinstance(jour := donnees.get("dernier_panier_non_vide"), str):
            self.dernier_panier_non_vide = jour
        if isinstance(suivie := donnees.get("liste_suivie"), str):
            self.liste_suivie = suivie
        self.articles_vus = table_des_vus(donnees.get("articles_vus"))
        if isinstance(liste_vus := donnees.get("liste_articles_vus"), str):
            self.liste_articles_vus = liste_vus
        if isinstance(precedents := donnees.get("libelles_precedents"), list):
            self.libelles_precedents = [str(libelle) for libelle in precedents]

    def _donnees(self) -> dict[str, Any]:
        return {
            "liens": self.liens,
            "souvenirs": self.souvenirs,
            "commandes_vues": self.commandes_vues,
            "attente_commande": self.attente_commande,
            "debut_fenetre": self.debut_fenetre,
            "dernier_panier_non_vide": self.dernier_panier_non_vide,
            "liste_suivie": self.liste_suivie,
            "articles_vus": self.articles_vus,
            "liste_articles_vus": self.liste_articles_vus,
            "libelles_precedents": self.libelles_precedents,
        }

    @callback
    def async_save(self) -> None:
        """Écriture différée (`DELAI_D_ECRITURE`) puis auditeurs prévenus ; HA écrit ce qui reste à l'arrêt.

        Mémoire fermée (entrée déchargée) : rien. L'entrée rechargée a sa propre instance, qui a relu le disque.
        """
        if self._fermee:
            return
        self._modifiee = True
        self._store.async_delay_save(self._donnees, DELAI_D_ECRITURE)
        self.async_notifier()

    async def async_fermer(self) -> None:
        """Déchargement : écrit tout de suite s'il y a eu un changement (la mémoire rechargée relit le disque), puis
        ferme la mémoire (toute sauvegarde ultérieure de cette instance est ignorée)."""
        self._fermee = True
        if self._modifiee:
            # `Store.async_save` annule aussi l'écriture différée en attente.
            await self._store.async_save(self._donnees())
            self._modifiee = False

    @callback
    def async_add_listener(self, auditeur: Callable[[], None]) -> Callable[[], None]:
        """Ajoute un auditeur ; renvoie de quoi le retirer."""
        self._auditeurs.append(auditeur)

        @callback
        def retirer() -> None:
            if auditeur in self._auditeurs:
                self._auditeurs.remove(auditeur)

        return retirer

    @callback
    def async_notifier(self) -> None:
        """Prévient les auditeurs d'un changement de la mémoire."""
        for auditeur in list(self._auditeurs):
            auditeur()


async def async_supprimer(hass: HomeAssistant, entry_id: str) -> None:
    """Efface le stockage d'une entrée supprimée."""
    await Store(hass, VERSION, cle_de_stockage(entry_id)).async_remove()

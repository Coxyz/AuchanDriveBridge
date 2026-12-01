"""Correspondances : articles de la liste de courses HA → produits favoris Auchan (calcul pur, sans requête).

Pour chaque article à faire, ou lié à un produit (`memoire.liens`) :
`{uid, libelle, etat, produits}` avec `etat` :
- `panier` : lié, et le produit lié est au panier ;
- `favori` : un seul produit envoyable possible (avec une offre, pas indisponible) : l'unique favori candidat
  envoyable, ou, sans favori candidat envoyable, le souvenir du libellé (`memoire.souvenirs`) ;
- `choix` : au moins deux produits envoyables distincts possibles (deux favoris candidats, ou un favori candidat et
  un souvenir qui désigne un autre produit) : l'utilisateur choisit, rien n'est envoyé directement ;
- `aucun` : rien d'envoyable directement.
`produits` : le souvenir en tête s'il est envoyable, puis les favoris candidats (forme d'un produit de `rechercher`,
`favori: true`), les envoyables d'abord, sans doublon ; un souvenir non envoyable vient à la fin. En état `favori`,
`produits[0]` est ce qu'envoie l'action `envoyer`.
Un article coché à la main et non lié n'est pas listé.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from .core.matching import candidates, normalize_label
from .formats import produit

if TYPE_CHECKING:
    from .core.models import Cart, Product

ETAT_PANIER = "panier"
ETAT_FAVORI = "favori"
ETAT_CHOIX = "choix"
ETAT_AUCUN = "aucun"

_FAIT = "completed"


class _Memoire(Protocol):
    liens: dict[str, dict[str, Any]]
    souvenirs: dict[str, dict[str, Any]]


def _envoyable(product: Product) -> bool:
    return product.available and product.offer_id is not None


def _depuis_le_souvenir(souvenir: dict[str, Any]) -> dict[str, Any]:
    """Produit retenu ailleurs que dans les favoris (recherche) : ce que la mémoire en garde, même forme."""
    return {
        "product_id": souvenir.get("product_id"),
        "offer_id": souvenir.get("offer_id"),
        "reference": None,
        "nom": souvenir.get("nom"),
        "marque": souvenir.get("marque"),
        "conditionnement": None,
        "prix": None,
        "prix_mesure": None,
        "disponible": True,  # inconnu : l'écriture au panier le dira
        "image": souvenir.get("image"),
        "favori": False,
    }


def _article(item: dict[str, Any], lien: dict[str, Any] | None, cart: Cart | None, favoris, memoire) -> dict:
    libelle = str(item.get("summary") or "")
    trouves: list[Product] = candidates(libelle, favoris)
    # Disponibles (avec offre) d'abord, l'ordre de pertinence gardé ensuite (tri stable).
    trouves.sort(key=lambda p: not _envoyable(p))
    envoyables = [p for p in trouves if _envoyable(p)]
    produits = [produit(p, favori=True) for p in trouves]

    # Produits envoyables possibles (identifiants distincts) : ils décident de l'état, une fois le souvenir compté.
    possibles = {p.product_id for p in envoyables}

    # Le souvenir n'est mis en tête que s'il est envoyable (offre connue, pas marqué indisponible) ; sinon c'est un
    # candidat ordinaire (laissé à sa place, ou ajouté à la fin s'il n'était pas candidat par les mots).
    cle = normalize_label(libelle) if libelle else ""
    souvenir = memoire.souvenirs.get(cle) if cle else None
    if isinstance(souvenir, dict) and souvenir.get("product_id"):
        favori = next((p for p in favoris if p.product_id == souvenir["product_id"]), None)
        if favori is None:
            # Produit retenu par la recherche, hors des favoris : choisi par l'utilisateur pour ce libellé.
            retenu = _depuis_le_souvenir(souvenir)
            if souvenir.get("offer_id") and souvenir.get("disponible") is not False:
                produits.insert(0, retenu)
                possibles.add(str(souvenir["product_id"]))
            else:
                produits.append({**retenu, "disponible": False})
        elif _envoyable(favori):
            if favori in trouves:
                produits.pop(trouves.index(favori))
            produits.insert(0, produit(favori, favori=True))
            possibles.add(favori.product_id)
        elif favori not in trouves:
            produits.append(produit(favori, favori=True))

    # Règle : `favori` (envoi direct) seulement s'il n'y a qu'un produit possible ; c'est alors `produits[0]`, ce
    # qu'`envoyer` (sans produit) envoie. Deux produits possibles ou plus : l'utilisateur choisit.
    etat = ETAT_CHOIX if len(possibles) >= 2 else ETAT_FAVORI if possibles else ETAT_AUCUN

    if lien is not None and cart is not None and cart.line_for(str(lien.get("product_id"))) is not None:
        etat = ETAT_PANIER
    return {"uid": item.get("uid"), "libelle": libelle, "etat": etat, "produits": produits}


def calculer(
    items: list[dict[str, Any]], cart: Cart | None, favoris: list[Product], memoire: _Memoire
) -> list[dict[str, Any]]:
    """Articles de la liste de courses (réponse de `todo.get_items`) avec leurs correspondances, dans leur ordre."""
    articles = []
    for item in items:
        lien = memoire.liens.get(item.get("uid"))  # type: ignore[arg-type]
        if item.get("status") == _FAIT and lien is None:
            continue  # coché à la main, sans lien : rien à proposer
        articles.append(_article(item, lien, cart, favoris, memoire))
    return articles

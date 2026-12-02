"""Fiche produit : page `/…/pr-<référence>` (HTML rendu par le serveur) et vignette `/product/<id>` (fragment).

Règle de la fiche : seul le bloc produit (`.product__wrapper`) est indispensable ; toute autre partie absente ou
illisible donne None (ou un tuple vide), jamais une erreur.
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from ..errors import SchemaChanged
from ..models import Nutrition, NutritionRow, ProductDetail, ProductFeature, ProductSection
from ._html import price_cents, text
from ._images import image_url, media_ids

# Référence dans un lien de fiche : « /prix-bas-filets-de-poulet-blanc/pr-C1163407 ».
REFERENCE_LINK_RE = re.compile(r"/pr-([A-Z]\d{1,15})(?![\w])")
_NUTRISCORE_RE = re.compile(r"=\s*([A-E])\s*$")
_EAN_RE = re.compile(r"(?<!\d)(\d{8}|\d{12,14})(?!\d)")
_BASE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*([^\s|]+)")
# Blocs de caractéristiques laissés de côté : coordonnées de l'exploitant (inutiles ici) et tableau nutritionnel (rendu
# à part, dans `nutrition`).
_SECTIONS_EXCLUES = {"contact", "valeurs nutritionnelles"}
_BLOC_DESCRIPTION = "description"
_BLOC_CARACTERISTIQUES = "caractéristiques"


def parse_product_reference(html: str) -> str | None:
    """Référence (« C1163407 ») du lien de fiche d'une vignette produit ; None sans lien de fiche."""
    soup = BeautifulSoup(html, "html.parser")
    for link in soup.select('a[href*="/pr-"]'):
        match = REFERENCE_LINK_RE.search(str(link.get("href") or ""))
        if match:
            return match.group(1)
    return None


def _nombre(raw: str | None) -> float | None:
    try:
        return float((raw or "").replace(",", ".").strip())
    except ValueError:
        return None


def _entier(raw: str | None) -> int | None:
    chiffres = re.sub(r"\D", "", raw or "")
    return int(chiffres) if chiffres else None


def _sans_libelle(valeur: str | None, libelle: str | None) -> str | None:
    """Valeur sans le libellé que le site répète parfois devant (« Ingrédients : Ingrédients : lait »)."""
    if not valeur or not libelle:
        return valeur
    motif = re.compile(rf"^\s*{re.escape(libelle)}\s*:\s*", re.IGNORECASE)
    while motif.match(valeur):
        valeur = motif.sub("", valeur, count=1)
    return valeur or None


def _blocs(wrapper: Tag) -> dict[str, Tag]:
    """Blocs de `section.product-description`, par titre en minuscules (« description », « caractéristiques »)."""
    blocs: dict[str, Tag] = {}
    for bloc in wrapper.select("section.product-description .product-description__block"):
        titre = text(bloc.select_one(".product-description__title"))
        if titre:
            blocs.setdefault(titre.casefold(), bloc)
    return blocs


def _description(wrapper: Tag, blocs: dict[str, Tag]) -> str | None:
    bloc = blocs.get(_BLOC_DESCRIPTION)
    contenu = text(bloc.select_one(".product-description__content")) if bloc else None
    return contenu or text(wrapper.select_one(".offer-selector__description"))


def _base(entete: str | None) -> str | None:
    """« Pour 100,0 g|ml » → « 100 g » ; None si illisible."""
    match = _BASE_RE.search(entete or "")
    if not match:
        return None
    quantite = match.group(1).replace(",", ".")
    nombre = float(quantite)
    lisible = str(int(nombre)) if nombre.is_integer() else match.group(1)
    return f"{lisible} {match.group(2)}"


def _nutrition(bloc: Tag) -> Nutrition | None:
    table = bloc.select_one("table.nutritionals__table") or bloc.select_one("table")
    if table is None:
        return None
    entetes = table.select("thead th")
    base = _base(text(entetes[1])) if len(entetes) > 1 else None
    if base is None:
        base = _base(text(table.select_one("caption")))
    lignes: list[NutritionRow] = []
    for tr in table.select("tbody tr"):
        cellules = tr.find_all(["td", "th"])
        if len(cellules) < 2:
            continue
        nom, valeur = text(cellules[0]), text(cellules[1])
        if nom and valeur:
            lignes.append(NutritionRow(nom, valeur))
    if not lignes:
        return None
    return Nutrition(base, tuple(lignes))


def _caracteristiques(bloc: Tag | None) -> tuple[tuple[ProductSection, ...], Nutrition | None, str | None]:
    """Sections (sans « Contact » ni « Valeurs nutritionnelles »), tableau nutritionnel et EAN (« Réf / EAN »)."""
    if bloc is None:
        return (), None, None
    sections: list[ProductSection] = []
    nutrition: Nutrition | None = None
    ean: str | None = None
    for groupe in bloc.select(".product-description__feature-wrapper"):
        titre = text(groupe.select_one(".product-description__feature-title"))
        if titre is None:
            # Bloc sans titre : « Réf / EAN : 646937 / 3254566469376 » (l'EAN est le dernier nombre de 8 à 14 chiffres).
            for ligne in groupe.select(".product-description__feature-group-wrapper"):
                if "ean" in (text(ligne.select_one(".product-description__feature-label")) or "").casefold():
                    nombres = _EAN_RE.findall(text(ligne.select_one(".product-description__feature-values")) or "")
                    ean = nombres[-1] if nombres else ean
            continue
        cle = titre.casefold()
        if cle == "valeurs nutritionnelles" or "nutritionals" in (groupe.get("class") or []):
            nutrition = nutrition or _nutrition(groupe)
            continue
        if cle in _SECTIONS_EXCLUES:
            continue
        lignes: list[ProductFeature] = []
        sous_groupes = groupe.select(".product-description__feature-group-wrapper")
        if sous_groupes:
            for ligne in sous_groupes:
                libelle = text(ligne.select_one(".product-description__feature-label"))
                valeur = _sans_libelle(text(ligne.select_one(".product-description__feature-values")), libelle)
                if valeur:
                    lignes.append(ProductFeature(libelle, valeur))
        else:
            valeur = _sans_libelle(text(groupe.select_one(".product-description__feature-values")), titre)
            if valeur:
                lignes.append(ProductFeature(None, valeur))
        if lignes:
            sections.append(ProductSection(titre, tuple(lignes)))
    return tuple(sections), nutrition, ean


def parse_product(html: str, *, url: str) -> ProductDetail:
    """Page de fiche produit → `ProductDetail` ; `url` : adresse absolue de la page (référence lue dedans d'abord).

    Pas de bloc produit → `SchemaChanged` (le site a changé, ou ce n'est pas une fiche).
    """
    soup = BeautifulSoup(html, "html.parser")
    wrapper = soup.select_one(".product__wrapper")
    if wrapper is None:
        raise SchemaChanged("fiche produit non reconnue : le site a peut-être changé")

    reference = REFERENCE_LINK_RE.search(url)
    if reference is None:
        partage = wrapper.select_one("[data-product-url]")
        reference = REFERENCE_LINK_RE.search(str(partage.get("data-product-url") or "")) if partage else None

    porteur = wrapper.select_one(".offer-selector[data-id]") or wrapper.select_one("[data-id]")
    nom_el = wrapper.select_one(".offer-selector__name--large h1") or wrapper.select_one("h1")
    nom_meta = wrapper.select_one('meta[itemprop="name"]')
    marque_el = wrapper.select_one(".offer-selector__brand")
    marque_meta = wrapper.select_one('meta[itemprop="brand"]')
    conditionnement = wrapper.select_one(".offer-selector__attributes .product-attribute")
    prix = wrapper.select_one('meta[itemprop="price"]')
    prix_mesure = wrapper.select_one(".product-price--smaller span")
    galerie = wrapper.select_one(".product-gallery")
    nutriscore_img = wrapper.select_one(".product-nutriscore img[alt]")
    nutriscore = _NUTRISCORE_RE.search(str(nutriscore_img.get("alt") or "")) if nutriscore_img else None
    note = wrapper.select_one('.offer-selector__rating meta[itemprop="ratingValue"]')
    avis = wrapper.select_one('.offer-selector__rating [itemprop="reviewCount"]')
    blocs = _blocs(wrapper)
    sections, nutrition, ean = _caracteristiques(blocs.get(_BLOC_CARACTERISTIQUES))
    if ean is None:
        flix = wrapper.select_one("[data-flix-ean]")
        ean_flix = str(flix.get("data-flix-ean") or "") if flix else ""
        ean = ean_flix if _EAN_RE.fullmatch(ean_flix) else None

    return ProductDetail(
        product_id=str(porteur.get("data-id")) if porteur else None,
        reference=reference.group(1) if reference else None,
        name=text(nom_el) or (str(nom_meta.get("content") or "").strip() or None if nom_meta else None),
        brand=text(marque_el) or (str(marque_meta.get("content") or "").strip() or None if marque_meta else None),
        packaging=text(conditionnement),
        price=price_cents(str(prix.get("content") or "")) if prix else None,
        unit_price=text(prix_mesure),
        # Photos du produit seulement : jamais un pictogramme (`PICTOSTEP…`).
        images=tuple(image_url(m) for m in media_ids(str(galerie)) if "PICTO" not in m) if galerie else (),
        nutriscore=nutriscore.group(1) if nutriscore else None,
        rating=_nombre(str(note.get("content") or "")) if note else None,
        reviews=_entier(avis.get_text()) if avis else None,
        description=_description(wrapper, blocs),
        sections=sections,
        nutrition=nutrition,
        ean=ean,
        url=url,
    )

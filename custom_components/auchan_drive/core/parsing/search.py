"""Vignettes produit : page de recherche ou page rayon (HTML)."""

from __future__ import annotations

from bs4 import BeautifulSoup, Tag

from ..errors import SchemaChanged
from ..models import Product
from ._html import REF_RE, price_cents
from ._images import product_image

# Présent dans toute page de recherche (résultats ou page rayon), même sans aucune vignette.
_SEARCH_PAGE_MARKER = "G.configuration.searchPages"
# Vignette produit du site (recherche, rayon, liste de courses).
THUMBNAIL_SELECTOR = 'article[itemtype="http://schema.org/Product"]'


def parse_thumbnail(art: Tag) -> Product | None:
    """Une vignette `product-thumbnail` → produit ; None pour une vignette sans id ou « fantôme » (sans nom)."""
    product_id = art.get("data-id")
    if not product_id:
        return None
    desc = art.select_one(".product-thumbnail__description")
    brand_el = desc.select_one('[itemprop="brand"]') if desc else None
    brand = brand_el.get_text(strip=True) if brand_el else None
    full = desc.get_text(" ", strip=True) if desc else ""
    name = full[len(brand) :].strip() if brand and full.startswith(brand) else full
    if not name:
        return None  # vignette « fantôme » (ni nom ni prix) : pas un produit

    packaging_el = art.select_one(".product-attribute")
    unit_el = next(
        (s for s in art.select(".product-thumbnail__attributes span[data-offer-id]") if "/" in s.get_text()),
        None,
    )
    price_meta = art.select_one('meta[itemprop="price"]')
    availability = art.select_one('meta[itemprop="availability"]')
    selector = art.select_one(".quantity-selector")
    link = art.select_one("a.productThumbnailLink")
    href = link.get("href") if link else None
    ref = REF_RE.search(href or "")
    classes = art.get("class") or []
    stock_raw = selector.get("data-stock") if selector else None

    return Product(
        product_id=product_id,
        offer_id=art.get("data-current-offer-id") or (selector.get("data-offer-id") if selector else None),
        seller_id=selector.get("data-seller-id") if selector else None,
        name=name,
        brand=brand,
        packaging=packaging_el.get_text(strip=True) if packaging_el else None,
        price=price_cents(price_meta.get("content") if price_meta else None),
        unit_price=unit_el.get_text(strip=True) if unit_el else None,
        available=(
            "outOfStock" not in classes and bool(availability and availability.get("content", "").endswith("InStock"))
        ),
        stock=int(stock_raw) if stock_raw and stock_raw.isdigit() else None,
        reference=ref.group(1) if ref else None,
        url=href,
        image=product_image(str(art)),
    )


def unique_products(articles: list[Tag]) -> list[Product]:
    """Produits des vignettes, dans l'ordre, sans doublon (les carrousels répètent les mêmes produits)."""
    products: dict[str, Product] = {}
    for art in articles:
        product = parse_thumbnail(art)
        if product is not None and product.product_id not in products:
            products[product.product_id] = product
    return list(products.values())


def parse_search(html: str) -> list[Product]:
    soup = BeautifulSoup(html, "html.parser")
    articles = soup.select(THUMBNAIL_SELECTOR)
    if not articles and _SEARCH_PAGE_MARKER not in html:
        # Ni vignette ni structure de page de recherche : le site a changé (ou ce n'est pas la bonne page).
        # Une page de recherche reconnue sans vignette est un résultat vide légitime.
        raise SchemaChanged("page de recherche non reconnue : le site a peut-être changé")
    return unique_products(articles)

"""Vignettes produit : page de recherche ou page rayon (HTML)."""

from __future__ import annotations

from bs4 import BeautifulSoup

from ..errors import SchemaChanged
from ..models import Product
from ._html import REF_RE, price_cents
from ._images import image_url, media_ids

# Présent dans toute page de recherche (résultats ou page rayon), même sans aucune vignette.
_SEARCH_PAGE_MARKER = "G.configuration.searchPages"


def parse_search(html: str) -> list[Product]:
    soup = BeautifulSoup(html, "html.parser")
    articles = soup.select('article[itemtype="http://schema.org/Product"]')
    if not articles and _SEARCH_PAGE_MARKER not in html:
        # Ni vignette ni structure de page de recherche : le site a changé (ou ce n'est pas la bonne page).
        # Une page de recherche reconnue sans vignette est un résultat vide légitime.
        raise SchemaChanged("page de recherche non reconnue : le site a peut-être changé")

    products: dict[str, Product] = {}
    for art in articles:
        product_id = art.get("data-id")
        if not product_id or product_id in products:
            continue  # les carrousels répètent les mêmes produits
        desc = art.select_one(".product-thumbnail__description")
        brand_el = desc.select_one('[itemprop="brand"]') if desc else None
        brand = brand_el.get_text(strip=True) if brand_el else None
        full = desc.get_text(" ", strip=True) if desc else ""
        name = full[len(brand) :].strip() if brand and full.startswith(brand) else full
        if not name:
            continue  # vignette « fantôme » (ni nom ni prix) : pas un produit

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
        images = media_ids(str(art))

        products[product_id] = Product(
            product_id=product_id,
            offer_id=art.get("data-current-offer-id") or (selector.get("data-offer-id") if selector else None),
            seller_id=selector.get("data-seller-id") if selector else None,
            name=name,
            brand=brand,
            packaging=packaging_el.get_text(strip=True) if packaging_el else None,
            price=price_cents(price_meta.get("content") if price_meta else None),
            unit_price=unit_el.get_text(strip=True) if unit_el else None,
            available=(
                "outOfStock" not in classes
                and bool(availability and availability.get("content", "").endswith("InStock"))
            ),
            stock=int(stock_raw) if stock_raw and stock_raw.isdigit() else None,
            reference=ref.group(1) if ref else None,
            url=href,
            image=image_url(images[0]) if images else None,
        )
    return list(products.values())

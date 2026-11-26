"""Fiche produit (HTML de /{slug}/pr-{ref})."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from ...domain.errors import SchemaChanged
from ...domain.models import ProductDetails
from ._html import REF_RE, price_cents
from ._html import text as _text
from .images import image_url, media_ids

_UNIT_PRICE_RE = re.compile(r"\d+(?:,\d+)?\s*€\s*/\s*[A-Za-zé]+")


def _strip_label(value: str, label: str | None) -> str:
    """Retire les « Libellé : » répétés en tête (ex. « Ingrédients : Ingrédients : LAIT… »)."""
    if not label:
        return value
    return re.sub(rf"^(?:{re.escape(label)}\s*:\s*)+", "", value).strip()


def _feature_value(wrapper: Tag, title: str | None) -> str:
    """Valeur d'une caractéristique : texte simple, ou paires « libellé : valeur »."""
    groups = wrapper.select(".product-description__feature-group-wrapper")
    if groups:
        parts = []
        for g in groups:
            label = _text(g.select_one(".product-description__feature-label"))
            values = " ".join(filter(None, (_text(v) for v in g.select(".product-description__feature-value"))))
            values = _strip_label(_strip_label(values, label), title)
            parts.append(f"{label} : {values}" if label and label != title else values)
        return _strip_label(" | ".join(parts), title)
    values = [_text(v) for v in wrapper.select(".product-description__feature-value")]
    return _strip_label(" | ".join(v for v in values if v), title)


def parse_product(html: str, url: str) -> ProductDetails:
    soup = BeautifulSoup(html, "html.parser")
    main = soup.select_one(".productWrapper") or soup
    gallery = soup.select_one(".product-gallery")
    product_id = (gallery.get("data-id") if gallery else None) or (
        (main.select_one("[data-product-id]") or {}).get("data-product-id")
    )
    if not product_id:
        raise SchemaChanged("fiche produit : identifiant introuvable (le site a peut-être changé)")

    name_meta = main.select_one('meta[itemprop="name"]')
    brand_el = main.select_one('[itemprop="brand"]')
    price_meta = main.select_one('meta[itemprop="price"]')
    availability = main.select_one('meta[itemprop="availability"]')
    price_box = main.select_one(".product-price__container")
    unit = _UNIT_PRICE_RE.search(_text(price_box) or "")
    selector = soup.select_one(f'.quantity-selector[data-product-id="{product_id}"]')
    ean_el = soup.select_one("[data-flix-ean]")
    ref_el = soup.select_one("[data-product-ref]")
    sku_el = soup.select_one("[data-product-sku]")
    rating = soup.select_one('[itemprop="ratingValue"]')
    reviews = soup.select_one('[itemprop="reviewCount"]')
    review_digits = re.sub(r"\D", "", _text(reviews) or (reviews.get("content", "") if reviews else ""))
    stock_raw = selector.get("data-stock") if selector else None
    ref_match = REF_RE.search(url)

    breadcrumb = []
    for item in soup.select('[itemprop="itemListElement"]'):
        el = item.select_one('[itemprop="name"]')
        label = (el.get("content") if el and el.name == "meta" else _text(el)) if el else None
        if label:
            breadcrumb.append(label)

    description = None
    sections: dict[str, dict[str, str]] = {}
    for block in soup.select(".product-description__block"):
        title = _text(block.select_one(".product-description__title"))
        if not title or title.startswith(("Avis clients", "La marque")):
            continue
        features = {}
        for wrapper in block.select(".product-description__feature-wrapper"):
            if "nutritionals" in (wrapper.get("class") or []):
                continue
            ftitle = _text(wrapper.select_one(".product-description__feature-title"))
            if ftitle:
                features[ftitle] = _feature_value(wrapper, ftitle)
        content = block.select_one(".product-description__content")
        if title == "Description":
            description = _text(content)
        elif features:
            sections[title] = features
        elif content is not None and _text(content):
            sections[title] = {"texte": _text(content)}

    nutrition = []
    table = soup.select_one("table.nutritionals__table")
    if table:
        for row in table.select("tbody tr"):
            cells = [_text(c) or "" for c in row.select("td, th")]
            if cells and cells[0]:
                nutrition.append(
                    {"nutriment": cells[0], "pour_100": cells[1] if len(cells) > 1 else "", "ajr": cells[2] if len(cells) > 2 else ""}
                )

    return ProductDetails(
        product_id=product_id,
        reference=(ref_el.get("data-product-ref") if ref_el else None) or (ref_match.group(1) if ref_match else None),
        sku=sku_el.get("data-product-sku") if sku_el else None,
        ean=ean_el.get("data-flix-ean") if ean_el else None,
        url=url,
        name=(name_meta.get("content") if name_meta else None) or _text(soup.select_one("h1")) or "",
        brand=(brand_el.get("content") if brand_el and brand_el.name == "meta" else _text(brand_el)),
        packaging=_text(main.select_one(".product-attribute")),
        price=price_cents(price_meta.get("content") if price_meta else None),
        unit_price=unit.group(0) if unit else None,
        available=bool(availability and availability.get("content", "").endswith("InStock")),
        stock=int(stock_raw) if stock_raw and stock_raw.isdigit() else None,
        offer_id=selector.get("data-offer-id") if selector else None,
        seller_id=selector.get("data-seller-id") if selector else None,
        rating=float(rating.get("content")) if rating and rating.get("content") else None,
        review_count=int(review_digits) if review_digits else None,
        breadcrumb=breadcrumb,
        images=[image_url(m) for m in media_ids(str(gallery))] if gallery else [],
        description=description,
        sections=sections,
        nutrition=nutrition,
    )

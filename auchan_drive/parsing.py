"""Parsing du HTML du site : vignettes produit, fiche produit, favoris, fidélité.

Ces pages n'ont pas d'équivalent JSON connu. On s'appuie sur des classes stables
(schema.org, BEM du site) et on échoue bruyamment (SchemaChanged) si la structure disparaît.
"""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, Tag

from .domain.errors import SchemaChanged
from .domain.models import FavoriteShelf, Loyalty, Money, Product, ProductDetails

_REF_RE = re.compile(r"/pr-(C\d+)")
_MEDIA_RE = re.compile(r"cdn\.auchan\.fr/media/([A-Za-z0-9_]+)/")
_EURO_RE = re.compile(r"(\d+(?:[  ]\d{3})*(?:,\d{1,2})?)\s*€")
_UNIT_PRICE_RE = re.compile(r"\d+(?:,\d+)?\s*€\s*/\s*[A-Za-zé]+")
CDN_MEDIA = "https://cdn.auchan.fr/media/{id}/B2CD/"


def image_url(media_id: str, width: int | None = None, fmt: str = "jpg") -> str:
    """URL d'une image produit. Sans `width` : l'image d'origine en JPEG.

    `fmt` : « jpg » ou « rw » (WebP, plus léger).
    """
    base = CDN_MEDIA.format(id=media_id)
    if width is None:
        return base
    return f"{base}?width={width}&height={width}&fit=pad&quality=90&format={fmt}"


def media_ids(fragment: str) -> list[str]:
    """Identifiants d'images CDN, dans l'ordre d'apparition, sans doublon."""
    return list(dict.fromkeys(_MEDIA_RE.findall(fragment)))


def _text(el: Tag | None) -> str | None:
    if el is None:
        return None
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)) or None


def _price_cents(raw: str | None) -> Money | None:
    if not raw:
        return None
    try:
        return Money(round(float(raw.replace(",", ".").replace(" ", "").replace(" ", "")) * 100))
    except ValueError:
        return None


def _euros(text: str | None) -> Money | None:
    match = _EURO_RE.search(text or "")
    return _price_cents(match.group(1)) if match else None


# ---------- vignettes (recherche, rayons, favoris) ----------


def parse_search(html: str) -> list[Product]:
    soup = BeautifulSoup(html, "html.parser")
    articles = soup.select('article[itemtype="http://schema.org/Product"]')
    if not articles and len(html) > 50_000:
        raise SchemaChanged("aucune vignette produit dans la page : le site a peut-être changé")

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
        ref = _REF_RE.search(href or "")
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
            price=_price_cents(price_meta.get("content") if price_meta else None),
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


# ---------- fiche produit ----------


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
    ref_match = _REF_RE.search(url)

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
        price=_price_cents(price_meta.get("content") if price_meta else None),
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


# ---------- favoris ----------


def parse_favorites_page(html: str) -> list[tuple[FavoriteShelf, bool]]:
    """Rayons de « Mes produits préférés ». Renvoie (rayon, à_charger_par_fragment)."""
    soup = BeautifulSoup(html, "html.parser")
    containers = soup.select(".wishlist-list__container")
    if not containers and len(html) > 50_000:
        raise SchemaChanged("page des favoris : aucun rayon trouvé (le site a peut-être changé)")
    shelves = []
    for cont in containers:
        title = _text(cont.select_one(".wishlist-shelves__title"))
        lazy = cont.select_one(".js-favoriteLazy[data-category-id]")
        link = cont.select_one("a.wishlist-shelves__link")
        node = lazy.get("data-category-id") if lazy else None
        if not node and link:
            match = re.search(r"/ca-(n\d+)", link.get("href", ""))
            node = match.group(1) if match else None
        shelves.append((FavoriteShelf(title or node or "?", node, parse_search(str(cont))), lazy is not None))
    return shelves


# ---------- fidélité ----------


def _mask(number: str | None) -> str | None:
    return f"…{number[-4:]}" if number and len(number) > 4 else number


def parse_loyalty(infos_html: str, page_html: str | None = None) -> Loyalty:
    """`infos_html` : fragment /client/accueil/loyalty-infos ; `page_html` : /fidelite/accueil (optionnel)."""
    infos = BeautifulSoup(infos_html, "html.parser")
    text = _text(infos) or ""
    amount = infos.select_one(".t-myLoyalty__amount")
    date = re.search(r"cagnotte au (\d{2}/\d{2}/\d{4})", text)
    card = re.search(r"N°\s*(\d{8,})", text)
    loyalty = Loyalty(
        balance=_euros(_text(amount) or text),
        balance_date=date.group(1) if date else None,
        expires=None,
        card_number_masked=_mask(card.group(1) if card else None),
        vouchers_to_activate=None,
        vouchers_savings=None,
        challenges_balance=None,
        challenges_progress=None,
        challenges_until=None,
    )
    if loyalty.balance is None and len(infos_html) > 500:
        raise SchemaChanged("fidélité : montant de la cagnotte introuvable (le site a peut-être changé)")
    if not page_html:
        return loyalty

    page = BeautifulSoup(page_html, "html.parser")
    for tag in page.select("script, style, svg"):
        tag.decompose()
    page_text = _text(page) or ""
    expires = re.search(r"Jusqu.au (\d{2}/\d{2}/\d{2,4})", page_text)
    loyalty.expires = expires.group(1) if expires else None
    summary = page.select_one(".vouchers-summary")
    if summary is not None:
        count = re.search(r"(\d+)\s+bons?", _text(summary) or "")
        loyalty.vouchers_to_activate = int(count.group(1)) if count else None
        loyalty.vouchers_savings = _euros(_text(summary.select_one(".vouchers-summary__amount")))
    challenge = page.select_one(".challenges-card")
    if challenge is not None:
        ctext = _text(challenge) or ""
        loyalty.challenges_balance = _euros(_text(challenge.select_one(".challenges-card__amount")))
        progress = re.search(r"(\d+\s*/\s*\d+)", _text(challenge.select_one(".challenges-card__progress")) or ctext)
        until = re.search(r"Jusqu.au (\d{2}/\d{2}/\d{2,4})", ctext)
        loyalty.challenges_progress = progress.group(1) if progress else None
        loyalty.challenges_until = until.group(1) if until else None
    return loyalty

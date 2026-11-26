"""Commandes du catalogue : search, product, favorites."""

from __future__ import annotations

import sys
import time
from dataclasses import asdict
from pathlib import Path

from ... import config
from ...auchan.client import AuchanClient
from .._common import dump, ensure_session


def cmd_search(client: AuchanClient, args) -> int:
    products = client.catalog.search(args.text)
    if args.json:
        dump([asdict(p) for p in products[: args.limit]])
        return 0 if products else 1
    if not products:
        print("Aucun produit.")
        return 1
    for p in products[: args.limit]:
        flag = "✓" if p.available else "✗"
        print(
            f"{flag} {p.brand or ''} {p.name} — {p.packaging or ''} — {p.price or 'prix ?'}"
            f"{' (' + p.unit_price + ')' if p.unit_price else ''}"
        )
        print(f"    productId {p.product_id}  offerId {p.offer_id}  stock {p.stock}  ref {p.reference}")
    if products and all(p.price is None for p in products):
        print("\n(Pas de prix : aucun drive choisi.)")
    return 0


def download_images(p, directory: Path, width: int | None) -> list[Path]:
    """Télécharge les images du produit (CDN public cdn.auchan.fr, sans cookies)."""
    import httpx

    from ...auchan.parsing.images import MEDIA_RE, image_url

    directory.mkdir(parents=True, exist_ok=True)
    saved = []
    with httpx.Client(timeout=30, headers={"User-Agent": config.DEFAULT_UA}) as http:
        for index, url in enumerate(p.images, start=1):
            media = MEDIA_RE.search(url).group(1)
            resp = http.get(image_url(media, width) if width else url)
            resp.raise_for_status()
            ext = ".webp" if "webp" in resp.headers.get("content-type", "") else ".jpg"
            path = directory / f"{p.reference or p.product_id}-{index}{ext}"
            path.write_bytes(resp.content)
            saved.append(path)
            time.sleep(0.3)
    return saved


def cmd_product(client: AuchanClient, args) -> int:
    p = client.catalog.product(args.ref)
    if args.json:
        dump(p)
    else:
        print(f"{p.brand or ''} {p.name} — {p.packaging or ''}".strip())
        print(f"  Prix       : {p.price or '?'}{' (' + p.unit_price + ')' if p.unit_price else ''} — {'en stock' if p.available else 'indisponible'} (stock {p.stock})")
        print(f"  Réf/EAN    : {p.reference} / {p.ean} — productId {p.product_id} — offerId {p.offer_id}")
        print(f"  Rayon      : {' › '.join(p.breadcrumb[1:-1]) or '?'}")
        print(f"  Note       : {p.rating if p.rating is not None else '?'} / 5 ({p.review_count or 0} avis)")
        print(f"  Images     : {len(p.images)}")
        for url in p.images:
            print(f"     {url}")
        if p.description:
            print(f"\nDescription :\n  {p.description}")
        for section, features in p.sections.items():
            print(f"\n{section} :")
            for key, value in features.items():
                print(f"  • {key} : {value}")
        if p.nutrition:
            print("\nValeurs nutritionnelles (pour 100 g|ml) :")
            for row in p.nutrition:
                print(f"  {row['nutriment']:32} {row['pour_100']:>10} {row['ajr']}")
    if args.images:
        saved = download_images(p, args.images, args.width)
        print(f"\n{len(saved)} image(s) enregistrée(s) dans {args.images}", file=sys.stderr if args.json else sys.stdout)
    return 0


def cmd_favorites(client: AuchanClient, args) -> int:
    ensure_session(client)
    shelves = client.catalog.favorites()
    if args.json:
        dump([asdict(s) for s in shelves])
        return 0
    total = sum(len(s.products) for s in shelves)
    print(f"{total} produits préférés dans {len(shelves)} rayons")
    for shelf in shelves:
        print(f"\n{shelf.name} ({len(shelf.products)})")
        for p in shelf.products:
            flag = "✓" if p.available else "✗"
            print(f"  {flag} {p.brand or ''} {p.name} — {p.packaging or ''} — {p.price or '?'}  [ref {p.reference}]")
    return 0


def add_search(sub) -> None:
    p = sub.add_parser("search", help="recherche de produits")
    p.add_argument("text")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--json", action="store_true", help="toutes les données, avec l'URL de l'image")
    p.set_defaults(handler=cmd_search)


def add_product(sub) -> None:
    p = sub.add_parser("product", help="fiche produit complète : infos, nutrition, images")
    p.add_argument("ref", help="référence (C1815434), chemin /…/pr-C… ou URL")
    p.add_argument("--json", action="store_true")
    p.add_argument("--images", type=Path, metavar="DOSSIER", help="télécharge les images dans ce dossier")
    p.add_argument("--width", type=int, help="largeur des images téléchargées (défaut : originale)")
    p.set_defaults(handler=cmd_product)


def add_favorites(sub) -> None:
    p = sub.add_parser("favorites", help="« Mes produits préférés », par rayon")
    p.add_argument("--json", action="store_true")
    p.set_defaults(handler=cmd_favorites)


def register(sub) -> None:
    add_search(sub)
    add_product(sub)
    add_favorites(sub)

"""CLI du POC : `uv run auchan --help`."""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

from . import config
from .auchan.client import AuchanClient
from .auchan.transport import make_transport
from .domain.errors import AuchanError, DataDomeChallenge, NeedsHuman, NotAuthenticated
from .domain.limits import MAX_QTY_PER_LINE
from .services.cart import set_quantity


def _print_store(client: AuchanClient) -> None:
    store = client.account.store()
    if store:
        print(f"Drive      : {store.name} ({', '.join(store.channels)}) — {store.address}")
        print(f"             seller {store.seller_id} | magasin {store.store_reference}")
    else:
        print("Drive      : aucun (connecte-toi et choisis un drive : `auchan login`)")


def cmd_status(client: AuchanClient, args) -> int:
    info = client.session.user_info()
    sso = None
    # Le SSO silencieux n'a de sens que si un login a déjà eu lieu sur ce profil.
    if not info.get("authenticated") and client.transport.profile.meta_file.exists():
        sso = client.session.refresh()
        info = client.session.user_info()
    print(f"Transport  : {client.transport.name}")
    print(
        "Connexion  : "
        + ("oui" if info.get("authenticated") else "non (anonyme)")
        + ("" if sso is None else f" — SSO silencieux : {'réussi' if sso else 'refusé'}")
    )
    _print_store(client)
    cart = client.cart.get()
    print(f"Panier     : {len(cart.lines)} ligne(s), total {cart.total or '?'} (version {cart.version})")
    return 0


def cmd_refresh(client: AuchanClient, args) -> int:
    before = client.transport.get_cookie("connect.sid")
    ok = client.session.refresh()
    after = client.transport.get_cookie("connect.sid")
    print(f"SSO silencieux : {'réussi' if ok else 'refusé (connexion humaine nécessaire)'}")
    print(f"connect.sid    : {'renouvelé' if before != after else 'inchangé'}")
    print(f"user-info      : authenticated={client.session.user_info().get('authenticated')}")
    return 0 if ok else 2


def _dump(obj) -> None:
    print(json.dumps(obj if isinstance(obj, (list, dict)) else asdict(obj), ensure_ascii=False, indent=1, default=str))


def cmd_product(client: AuchanClient, args) -> int:
    p = client.catalog.product(args.ref)
    if args.json:
        _dump(p)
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


def download_images(p, directory: Path, width: int | None) -> list[Path]:
    """Télécharge les images du produit (CDN public cdn.auchan.fr, sans cookies)."""
    import httpx

    from .auchan.parsing.images import MEDIA_RE, image_url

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


def cmd_favorites(client: AuchanClient, args) -> int:
    _session(client)
    shelves = client.catalog.favorites()
    if args.json:
        _dump([asdict(s) for s in shelves])
        return 0
    total = sum(len(s.products) for s in shelves)
    print(f"{total} produits préférés dans {len(shelves)} rayons")
    for shelf in shelves:
        print(f"\n{shelf.name} ({len(shelf.products)})")
        for p in shelf.products:
            flag = "✓" if p.available else "✗"
            print(f"  {flag} {p.brand or ''} {p.name} — {p.packaging or ''} — {p.price or '?'}  [ref {p.reference}]")
    return 0


def cmd_loyalty(client: AuchanClient, args) -> int:
    _session(client)
    loyalty = client.account.loyalty(full=not args.quick)
    if args.json:
        _dump(loyalty)
        return 0
    print(f"Cagnotte Waaoh! : {loyalty.balance or '?'}" + (f" (au {loyalty.balance_date})" if loyalty.balance_date else ""))
    if loyalty.expires:
        print(f"Valable jusqu'au : {loyalty.expires}")
    print(f"Carte           : {loyalty.card_number_masked or '?'}")
    if loyalty.vouchers_to_activate is not None:
        print(f"Bons à activer  : {loyalty.vouchers_to_activate} (pour économiser {loyalty.vouchers_savings or '?'})")
    if loyalty.challenges_progress is not None:
        print(
            f"Défis Waaoh!    : {loyalty.challenges_progress}, cagnotte défis {loyalty.challenges_balance or '?'}"
            + (f", jusqu'au {loyalty.challenges_until}" if loyalty.challenges_until else "")
        )
    return 0


def cmd_search(client: AuchanClient, args) -> int:
    products = client.catalog.search(args.text)
    if args.json:
        _dump([asdict(p) for p in products[: args.limit]])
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


def cmd_cart(client: AuchanClient, args) -> int:
    _session(client)
    cart = client.cart.get()
    if args.raw:
        _dump(client.cart.last_raw)
        return 0
    if args.json:
        _dump(cart)
        return 0
    print(f"Panier {cart.cart_id} (version {cart.version}) — total {cart.total or '?'}")
    for line in cart.lines:
        warn = "" if line.actual == line.desired else f"  ⚠ demandé {line.desired}"
        print(f"  {line.actual} × {line.brand or ''} {line.name} — {line.unit_price} = {line.total}{warn}")
        print(f"      productId {line.product_id}  offerId {line.offer_id}  EAN {line.ean}  max {line.max_qty}")
    return 0


def cmd_set(client: AuchanClient, args) -> int:
    _session(client)
    res = set_quantity(client, args.product_id, args.offer_id, args.qty, force=args.force)
    name = res.line.name if res.line else args.product_id
    print(f"{name} : demandé {res.requested}, obtenu {res.actual} — panier {res.cart.total} (version {res.cart.version})")
    if res.cart.revised:
        print(f"Révisions signalées par Auchan : {res.cart.revised}")
    return 0 if res.ok else 1


def cmd_set_store(client: AuchanClient, args) -> int:
    store = client.account.set_pickup_store(args.seller_id, args.store_ref, zipcode=args.zipcode, city=args.city)
    print(f"Drive choisi : {store.name} — {store.address}")
    return 0


def cmd_smoke(client: AuchanClient, args) -> int:
    """Test de bout en bout : recherche → ajout → relecture → retrait, sans toucher au reste du panier."""
    started = time.monotonic()
    info = _session(client)
    print(f"• transport {client.transport.name} | connexion : {'oui' if info.get('authenticated') else 'non (anonyme)'}")
    store = client.account.store()
    if not store:
        raise AuchanError("aucun drive choisi : `auchan login` (ou `auchan set-store` en anonyme)")
    print(f"• drive : {store.name}")

    products = client.catalog.search(args.query)
    cart = client.cart.get()
    in_cart = {line.product_id for line in cart.lines}
    candidate = next((p for p in products if p.available and p.offer_id and p.product_id not in in_cart), None)
    if not candidate:
        raise AuchanError(f"aucun produit disponible (et absent du panier) pour « {args.query} »")
    print(f"• recherche « {args.query} » : {len(products)} produits ; test avec {candidate.brand} {candidate.name} ({candidate.price})")
    print(f"• panier avant : {len(cart.lines)} ligne(s), {cart.total}")

    added = False
    try:
        res = set_quantity(client, candidate.product_id, candidate.offer_id, 1, seller_id=candidate.seller_id)
        added = res.line is not None
        assert res.ok, f"ajout : demandé 1, obtenu {res.actual} (révisions : {res.cart.revised})"
        print(f"• ajout : ok (ligne {res.line.line_id[:8]}…, {res.line.unit_price})")

        reread = client.cart.get().line_for(candidate.product_id)
        assert reread and reread.actual == 1, "relecture : la ligne ajoutée est introuvable"
        print("• relecture du panier : ok")

        res0 = set_quantity(client, candidate.product_id, candidate.offer_id, 0, seller_id=candidate.seller_id)
        assert res0.line is None, "retrait : la ligne est toujours là"
        added = False
        print(f"• retrait : ok — panier après : {len(res0.cart.lines)} ligne(s), {res0.cart.total}")
    finally:
        if added:
            print("⚠ nettoyage : tentative de retrait du produit de test…")
            try:
                set_quantity(client, candidate.product_id, candidate.offer_id, 0, seller_id=candidate.seller_id)
            except AuchanError as exc:
                print(f"⚠ retrait impossible ({exc}) : retire « {candidate.name} » à la main.")

    print(f"\n✅ Smoke test réussi en {time.monotonic() - started:.1f} s, {client.transport.request_count} requêtes ({client.transport.name}).")
    return 0


def cmd_import_chrome(profile: config.Profile, args) -> int:
    from .desktop.chrome_import import import_session, preview

    selected, profiles, names = preview(args.chrome_profile)
    if len(profiles) > 1:
        print("Profils Chrome avec une session auchan.fr :")
        for p in profiles:
            print(f"  {'→' if p is selected or p.directory == selected.directory else ' '} {p.name} ({p.directory})")
    print(f"Profil Chrome : {selected.name} ({selected.directory})")
    print(f"Cookies à importer ({len(names)}) : {', '.join(names)}")
    if args.dry_run:
        print("\n(--dry-run : rien n'a été lu dans le trousseau ni écrit.)")
        return 0
    print("\nmacOS va demander l'accès à « Chrome Safe Storage » : clique sur « Autoriser ».")
    result = import_session(profile, args.chrome_profile)
    print(f"Cookies Keycloak importés dans {profile.storage_file} (droits 600).")
    if not result.remember_me:
        print(
            "⚠ Pas de cookie KEYCLOAK_REMEMBER_ME : la session ne se renouvellera peut-être pas seule.\n"
            "  Pour une session durable, déconnecte-toi puis reconnecte-toi dans Chrome en cochant\n"
            "  « Se souvenir de moi », et relance cette commande."
        )
    # Le POC se crée sa propre session www (SSO silencieux), indépendante de celle de ton Chrome.
    with make_transport("http", profile, verbose=args.verbose) as transport:
        client = AuchanClient(transport)
        if not client.session.refresh() or not client.session.user_info().get("authenticated"):
            raise NotAuthenticated("le SSO silencieux a refusé les cookies importés : reconnecte-toi dans Chrome")
    print("Session du POC créée (indépendante de ton Chrome). Ensuite : uv run auchan status")
    return 0


def _session(client: AuchanClient) -> dict:
    """Profil déjà connecté : renouvelle la session si besoin (SSO silencieux) au lieu de
    continuer en anonyme sur un autre panier. Profil anonyme : simple lecture de l'état."""
    if client.transport.profile.meta_file.exists():
        return client.session.ensure(require_auth=True)
    return client.session.user_info()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="auchan", description="POC : piloter son compte Auchan Drive par programme.")
    parser.add_argument("--profile", default="default", help="profil de session dans state/ (défaut : default)")
    parser.add_argument("--transport", choices=["http", "browser"], default="http", help="http = sans navigateur (défaut)")
    parser.add_argument("-v", "--verbose", action="store_true", help="affiche chaque requête")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("login", help="ouvre Chrome : connexion manuelle + choix du drive, puis exporte la session")
    p = sub.add_parser("import-chrome", help="réutilise la session auchan.fr de ton Chrome habituel (macOS)")
    p.add_argument("--chrome-profile", help="profil Chrome (dossier ou nom affiché) ; défaut : le plus récent")
    p.add_argument("--dry-run", action="store_true", help="montre ce qui serait importé, sans trousseau")
    sub.add_parser("status", help="connexion, drive et panier")
    sub.add_parser("refresh", help="teste le renouvellement de session sans navigateur (SSO silencieux)")
    p = sub.add_parser("search", help="recherche de produits")
    p.add_argument("text")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--json", action="store_true", help="toutes les données, avec l'URL de l'image")
    p = sub.add_parser("product", help="fiche produit complète : infos, nutrition, images")
    p.add_argument("ref", help="référence (C1815434), chemin /…/pr-C… ou URL")
    p.add_argument("--json", action="store_true")
    p.add_argument("--images", type=Path, metavar="DOSSIER", help="télécharge les images dans ce dossier")
    p.add_argument("--width", type=int, help="largeur des images téléchargées (défaut : originale)")
    p = sub.add_parser("favorites", help="« Mes produits préférés », par rayon")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("loyalty", help="cagnotte Waaoh!, bons à activer, défis")
    p.add_argument("--json", action="store_true")
    p.add_argument("--quick", action="store_true", help="cagnotte seule (1 requête au lieu de 2)")
    p = sub.add_parser("cart", help="contenu du panier")
    p.add_argument("--json", action="store_true", help="panier simplifié en JSON")
    p.add_argument("--raw", action="store_true", help="réponse brute d'Auchan (toutes les données produit)")
    p = sub.add_parser("set", help="fixe la quantité d'un produit (0 = retirer)")
    p.add_argument("product_id")
    p.add_argument("offer_id")
    p.add_argument("qty", type=int)
    p.add_argument("--force", action="store_true", help=f"autorise plus de {MAX_QTY_PER_LINE}")
    p = sub.add_parser("set-store", help="choisit un drive par ses identifiants (utile en anonyme)")
    p.add_argument("--seller-id", required=True)
    p.add_argument("--store-ref", required=True)
    p.add_argument("--zipcode", default="")
    p.add_argument("--city", default="")
    p = sub.add_parser("smoke", help="test de bout en bout : recherche, ajout, relecture, retrait")
    p.add_argument("--query", default="lait demi-écrémé")
    p = sub.add_parser("capture", help="enregistre les routes pendant que tu navigues dans Chrome")
    p.add_argument("--out", type=Path)
    p = sub.add_parser("routes", help="résume des captures en catalogue de routes (Markdown)")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--out", type=Path)

    args = parser.parse_args(argv)
    profile = config.Profile(args.profile)

    try:
        if args.cmd == "login":
            from .desktop.browser import login

            login(profile)
            return 0
        if args.cmd == "import-chrome":
            return cmd_import_chrome(profile, args)
        if args.cmd == "capture":
            from .desktop.browser import capture
            from .desktop.routes import load, summarize, to_markdown

            out = capture(profile, args.out)
            print(to_markdown(summarize(load([out]))))
            return 0
        if args.cmd == "routes":
            from .desktop.routes import load, summarize, to_markdown

            md = to_markdown(summarize(load(args.files)))
            if args.out:
                args.out.write_text(md, encoding="utf-8")
                print(f"Catalogue écrit dans {args.out}")
            else:
                print(md)
            return 0

        handlers = {
            "status": cmd_status,
            "refresh": cmd_refresh,
            "search": cmd_search,
            "product": cmd_product,
            "favorites": cmd_favorites,
            "loyalty": cmd_loyalty,
            "cart": cmd_cart,
            "set": cmd_set,
            "set-store": cmd_set_store,
            "smoke": cmd_smoke,
        }
        with make_transport(args.transport, profile, verbose=args.verbose) as transport:
            return handlers[args.cmd](AuchanClient(transport), args)
    except DataDomeChallenge as exc:
        print(f"⛔ {exc}", file=sys.stderr)
        return 3
    except NotAuthenticated as exc:
        print(f"🔒 {exc}", file=sys.stderr)
        return 2
    except NeedsHuman as exc:
        print(f"🙋 {exc}", file=sys.stderr)
        return 2
    except (AuchanError, AssertionError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

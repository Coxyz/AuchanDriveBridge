"""Commandes du panier : cart, set, smoke."""

from __future__ import annotations

import time

from ...auchan.client import AuchanClient
from ...domain.errors import AuchanError
from ...domain.limits import MAX_QTY_PER_LINE
from ...services.cart import set_quantity
from .._common import dump, ensure_session


def cmd_cart(client: AuchanClient, args) -> int:
    ensure_session(client)
    cart = client.cart.get()
    if args.raw:
        dump(client.cart.last_raw)
        return 0
    if args.json:
        dump(cart)
        return 0
    print(f"Panier {cart.cart_id} (version {cart.version}) — total {cart.total or '?'}")
    for line in cart.lines:
        warn = "" if line.actual == line.desired else f"  ⚠ demandé {line.desired}"
        print(f"  {line.actual} × {line.brand or ''} {line.name} — {line.unit_price} = {line.total}{warn}")
        print(f"      productId {line.product_id}  offerId {line.offer_id}  EAN {line.ean}  max {line.max_qty}")
    return 0


def cmd_set(client: AuchanClient, args) -> int:
    ensure_session(client)
    res = set_quantity(client, args.product_id, args.offer_id, args.qty, force=args.force)
    name = res.line.name if res.line else args.product_id
    print(f"{name} : demandé {res.requested}, obtenu {res.actual} — panier {res.cart.total} (version {res.cart.version})")
    if res.cart.revised:
        print(f"Révisions signalées par Auchan : {res.cart.revised}")
    return 0 if res.ok else 1


def cmd_smoke(client: AuchanClient, args) -> int:
    """Test de bout en bout : recherche → ajout → relecture → retrait, sans toucher au reste du panier."""
    started = time.monotonic()
    info = ensure_session(client)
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


def add_cart(sub) -> None:
    p = sub.add_parser("cart", help="contenu du panier")
    p.add_argument("--json", action="store_true", help="panier simplifié en JSON")
    p.add_argument("--raw", action="store_true", help="réponse brute d'Auchan (toutes les données produit)")
    p.set_defaults(handler=cmd_cart)


def add_set(sub) -> None:
    p = sub.add_parser("set", help="fixe la quantité d'un produit (0 = retirer)")
    p.add_argument("product_id")
    p.add_argument("offer_id")
    p.add_argument("qty", type=int)
    p.add_argument("--force", action="store_true", help=f"autorise plus de {MAX_QTY_PER_LINE}")
    p.set_defaults(handler=cmd_set)


def add_smoke(sub) -> None:
    p = sub.add_parser("smoke", help="test de bout en bout : recherche, ajout, relecture, retrait")
    p.add_argument("--query", default="lait demi-écrémé")
    p.set_defaults(handler=cmd_smoke)


def register(sub) -> None:
    add_cart(sub)
    add_set(sub)
    add_smoke(sub)

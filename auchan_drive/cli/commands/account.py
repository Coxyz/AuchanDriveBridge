"""Commandes du compte : loyalty, set-store."""

from __future__ import annotations

from ...auchan.client import AuchanClient
from .._common import dump, ensure_session


def cmd_loyalty(client: AuchanClient, args) -> int:
    ensure_session(client)
    loyalty = client.account.loyalty(full=not args.quick)
    if args.json:
        dump(loyalty)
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


def cmd_set_store(client: AuchanClient, args) -> int:
    store = client.account.set_pickup_store(args.seller_id, args.store_ref, zipcode=args.zipcode, city=args.city)
    print(f"Drive choisi : {store.name} — {store.address}")
    return 0


def cmd_slots(client: AuchanClient, args) -> int:
    slot = client.account.next_slot()
    print(f"Prochain créneau : {slot.text}" if slot else "Aucun créneau annoncé")
    return 0


def add_slots(sub) -> None:
    p = sub.add_parser("slots", help="prochain créneau de retrait annoncé (lecture seule)")
    p.set_defaults(handler=cmd_slots)


def add_loyalty(sub) -> None:
    p = sub.add_parser("loyalty", help="cagnotte Waaoh!, bons à activer, défis")
    p.add_argument("--json", action="store_true")
    p.add_argument("--quick", action="store_true", help="cagnotte seule (1 requête au lieu de 2)")
    p.set_defaults(handler=cmd_loyalty)


def add_set_store(sub) -> None:
    p = sub.add_parser("set-store", help="choisit un drive par ses identifiants (utile en anonyme)")
    p.add_argument("--seller-id", required=True)
    p.add_argument("--store-ref", required=True)
    p.add_argument("--zipcode", default="")
    p.add_argument("--city", default="")
    p.set_defaults(handler=cmd_set_store)

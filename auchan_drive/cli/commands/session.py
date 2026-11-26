"""Commandes de session : status, refresh."""

from __future__ import annotations

from ...auchan.client import AuchanClient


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


def add_status(sub) -> None:
    sub.add_parser("status", help="connexion, drive et panier").set_defaults(handler=cmd_status)


def add_refresh(sub) -> None:
    sub.add_parser(
        "refresh", help="teste le renouvellement de session sans navigateur (SSO silencieux)"
    ).set_defaults(handler=cmd_refresh)


def register(sub) -> None:
    add_status(sub)
    add_refresh(sub)

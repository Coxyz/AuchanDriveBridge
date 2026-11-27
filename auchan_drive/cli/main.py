"""Point d'entrée de la CLI `auchan` : analyse des arguments, dispatch, codes de sortie."""

from __future__ import annotations

import argparse
import sys

from .. import config
from ..auchan.client import AuchanClient
from ..auchan.transport import make_transport
from ..domain.errors import AuchanError, DataDomeChallenge, NeedsHuman, NotAuthenticated
from ..storage.state import read_blocked
from .commands import account, cart, catalog, serve, session, tools


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="auchan", description="POC : piloter son compte Auchan Drive par programme.")
    parser.add_argument(
        "--profile",
        default=None,
        help="profil de session dans state/ (défaut : default ; pour serve : AUCHAN_API_PROFILE, sinon default)",
    )
    parser.add_argument("--transport", choices=["http", "browser"], default="http", help="http = sans navigateur (défaut)")
    parser.add_argument("-v", "--verbose", action="store_true", help="affiche chaque requête")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # Ordre d'affichage de l'aide, inchangé depuis le module unique : les groupes s'entrelacent,
    # d'où l'enregistrement commande par commande ; cette liste est la seule source de vérité.
    tools.add_login(sub)
    tools.add_import_chrome(sub)
    session.add_status(sub)
    session.add_refresh(sub)
    catalog.add_search(sub)
    catalog.add_product(sub)
    catalog.add_favorites(sub)
    account.add_loyalty(sub)
    cart.add_cart(sub)
    cart.add_set(sub)
    account.add_set_store(sub)
    cart.add_smoke(sub)
    tools.add_capture(sub)
    tools.add_routes(sub)
    account.add_slots(sub)
    tools.add_unblock(sub)
    serve.add_serve(sub)
    return parser


# Commandes permises sur un profil bloqué par DataDome : celles qui servent à en sortir (connexion
# humaine, déblocage), `routes` (fichiers locaux seulement) et `serve` (la passerelle démarre
# `blocked` et n'appelle pas Auchan).
ALLOWED_WHEN_BLOCKED = frozenset({"unblock", "login", "import-chrome", "routes", "serve"})


def _blocked_message(profile: config.Profile) -> str | None:
    """Message de refus si la base de l'API du profil est `blocked` (la base n'est jamais créée ici)."""
    blocked = read_blocked(profile.db_file)
    if blocked is None:
        return None
    since = f" depuis {blocked['since']}" if isinstance(blocked.get("since"), str) else ""
    return (
        f"Profil {profile.name} bloqué par DataDome{since} : aucune requête envoyée. Résous le challenge "
        "à la main dans le Chrome du profil (`auchan login`), puis lance `auchan unblock`."
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # `None` = option absente : `serve` se rabat alors sur AUCHAN_API_PROFILE (voir commands/serve.py).
    profile = config.Profile(args.profile or "default")

    if args.cmd not in ALLOWED_WHEN_BLOCKED:
        refusal = _blocked_message(profile)
        if refusal is not None:
            print(f"⛔ {refusal}", file=sys.stderr)
            return 3

    try:
        if getattr(args, "standalone", False):
            return args.handler(profile, args)
        with make_transport(args.transport, profile, verbose=args.verbose) as transport:
            return args.handler(AuchanClient(transport), args)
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

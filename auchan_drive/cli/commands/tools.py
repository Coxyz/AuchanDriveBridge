"""Outils sans client Auchan : login, import-chrome, capture, routes (Mac) et unblock.

Leurs handlers reçoivent `(profile, args)` (marqués `standalone=True`) et importent `desktop` à la demande.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from ... import config
from ...auchan.client import AuchanClient
from ...auchan.transport import make_transport
from ...domain.errors import AuchanError, NotAuthenticated


def _require_desktop(command: str, module: str) -> None:
    """Vérifie l'extra `desktop` AVANT de commencer : `uv run` sans `--extra desktop` le désinstalle."""
    if importlib.util.find_spec(module) is None:
        raise AuchanError(
            f"module « {module} » absent : les outils Mac sont dans l'extra `desktop`.\n"
            f"   Lance : uv run --extra desktop auchan {command}"
        )


def cmd_login(profile: config.Profile, args) -> int:
    _require_desktop("login", "playwright")
    from ...desktop.browser import login

    login(profile)
    return 0


def cmd_import_chrome(profile: config.Profile, args) -> int:
    _require_desktop("import-chrome", "cryptography")
    from ...desktop.chrome_import import import_session, preview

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


def cmd_capture(profile: config.Profile, args) -> int:
    _require_desktop("capture", "playwright")
    from ...desktop.browser import capture
    from ...desktop.routes import load, summarize, to_markdown

    out = capture(profile, args.out)
    print(to_markdown(summarize(load([out]))))
    return 0


def cmd_routes(profile: config.Profile, args) -> int:
    from ...desktop.routes import load, summarize, to_markdown

    md = to_markdown(summarize(load(args.files)))
    if args.out:
        args.out.write_text(md, encoding="utf-8")
        print(f"Catalogue écrit dans {args.out}")
    else:
        print(md)
    return 0


def cmd_unblock(profile: config.Profile, args) -> int:
    """Lève le blocage DataDome persistant de la passerelle. Ne touche qu'à la base : marche serveur arrêté.

    Profil : même règle que `serve` (`--profile` > `AUCHAN_API_PROFILE` > `default`). Sans base, rien
    n'est créé : code 1.
    """
    from ...storage.db import Database
    from ...storage.jobs import JobRepo
    from ...storage.state import BLOCKED_KEY, StateRepo
    from ...worker import BLOCKED_JOB_ERROR

    # `args.profile` vaut None sans l'option (voir main.py) : on suit alors le profil de l'API.
    profile = config.Profile(args.profile or config.api_profile_name(), root=profile.root)
    if not profile.db_file.exists():
        print(f"❌ aucune base pour le profil {profile.name} ({profile.db_file}) : rien à débloquer.", file=sys.stderr)
        return 1
    db = Database(profile.db_file)
    try:
        states = StateRepo(db)
        was_blocked = states.get(BLOCKED_KEY) is not None
        states.set(BLOCKED_KEY, None)
        # Tâches arrêtées par DataDome : closes (purgeables), jamais rejouées d'office.
        failed = JobRepo(db).fail_blocked(BLOCKED_JOB_ERROR)
    finally:
        db.close()
    jobs = f" ; {failed} tâche(s) bloquée(s) passée(s) en échec, à renvoyer" if failed else ""
    if was_blocked:
        print(f"Passerelle débloquée{jobs} : redémarre `auchan serve` pour qu'elle reparte.")
    else:
        print(f"Passerelle non bloquée{jobs or ' : rien à faire'}.")
    return 0


def add_login(sub) -> None:
    sub.add_parser(
        "login", help="ouvre Chrome : connexion manuelle + choix du drive, puis exporte la session"
    ).set_defaults(handler=cmd_login, standalone=True)


def add_import_chrome(sub) -> None:
    p = sub.add_parser("import-chrome", help="réutilise la session auchan.fr de ton Chrome habituel (macOS)")
    p.add_argument("--chrome-profile", help="profil Chrome (dossier ou nom affiché) ; défaut : le plus récent")
    p.add_argument("--dry-run", action="store_true", help="montre ce qui serait importé, sans trousseau")
    p.set_defaults(handler=cmd_import_chrome, standalone=True)


def add_capture(sub) -> None:
    p = sub.add_parser("capture", help="enregistre les routes pendant que tu navigues dans Chrome")
    p.add_argument("--out", type=Path)
    p.set_defaults(handler=cmd_capture, standalone=True)


def add_routes(sub) -> None:
    p = sub.add_parser("routes", help="résume des captures en catalogue de routes (Markdown)")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--out", type=Path)
    p.set_defaults(handler=cmd_routes, standalone=True)


def add_unblock(sub) -> None:
    sub.add_parser(
        "unblock", help="lève le blocage DataDome de l'API (après résolution du challenge à la main)"
    ).set_defaults(handler=cmd_unblock, standalone=True)

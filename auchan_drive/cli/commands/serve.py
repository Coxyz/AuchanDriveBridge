"""`auchan serve` : lance l'API locale (FastAPI + uvicorn, un seul worker).

Réglages lus dans l'environnement (`ApiSettings.from_env()`), puis `--host` et `--port` l'emportent.
Profil : option globale `--profile` > `AUCHAN_API_PROFILE` > `default`. Écoute locale uniquement, sauf `--allow-lan` explicite.
"""

from __future__ import annotations

import dataclasses
import sys

from ... import config

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def cmd_serve(profile: config.Profile, args) -> int:
    if args.host not in LOCAL_HOSTS and not args.allow_lan:
        print(
            f"❌ refus d'écouter sur {args.host} : l'API n'écoute que sur 127.0.0.1, localhost ou ::1.\n"
            "   Pour l'ouvrir au réseau local (jeton Bearer toujours exigé), ajoute --allow-lan.",
            file=sys.stderr,
        )
        return 1
    if not 1 <= args.port <= 65535:
        print(f"❌ port invalide : {args.port} (1 à 65535)", file=sys.stderr)
        return 1
    try:
        settings = config.ApiSettings.from_env()
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    # `args.profile` vaut None sans l'option : le profil lu par `from_env()` (AUCHAN_API_PROFILE ou default) reste.
    settings = dataclasses.replace(settings, profile=args.profile or settings.profile, host=args.host, port=args.port)

    # Imports tardifs : FastAPI et uvicorn ne sont chargés que pour cette commande.
    import uvicorn

    from ...api.app import create_app
    from ...api.server import LOG_CONFIG, SafeASGI

    if args.host not in LOCAL_HOSTS:
        wildcard = " : 0.0.0.0 ou :: écoute sur toutes les interfaces" if args.host in ("0.0.0.0", "::") else ""
        print(
            f"⚠ API ouverte au réseau local (LAN) sur {args.host}:{args.port} (--allow-lan){wildcard}.",
            file=sys.stderr,
        )
    print(
        f"API AuchanDriveBridge : http://{args.host}:{args.port}/docs (profil {settings.profile}). Ctrl-C pour arrêter.",
        file=sys.stderr,
    )
    uvicorn.run(
        SafeASGI(create_app(settings)),
        host=settings.host,
        port=settings.port,
        workers=1,
        log_config=LOG_CONFIG,
        access_log=False,
    )
    return 0


def add_serve(sub) -> None:
    p = sub.add_parser("serve", help="lance l'API locale (jeton dans AUCHAN_API_TOKENS)")
    p.add_argument("--host", default="127.0.0.1", help="adresse d'écoute (défaut : 127.0.0.1)")
    p.add_argument(
        "--port", type=int, default=config.DEFAULT_API_PORT, help=f"port d'écoute (défaut : {config.DEFAULT_API_PORT})"
    )
    p.add_argument("--allow-lan", action="store_true", help="autorise une adresse autre que locale")
    p.set_defaults(handler=cmd_serve, standalone=True)

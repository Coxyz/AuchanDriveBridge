"""Le parseur expose exactement les sous-commandes attendues."""

from auchan_drive.cli.main import build_parser

COMMANDES = [
    "login", "import-chrome", "status", "refresh", "search", "product", "favorites",
    "loyalty", "cart", "set", "set-store", "smoke", "capture", "routes",
    "slots", "unblock", "serve",
]


def test_sous_commandes_exactes():
    action = next(a for a in build_parser()._actions if a.dest == "cmd")
    assert list(action.choices) == COMMANDES

"""Chemins, profils et réglages du POC."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_URL = "https://www.auchan.fr"

PROJECT_DIR = Path(__file__).resolve().parent.parent
STATE_DIR = Path(os.environ.get("AUCHAN_STATE_DIR", PROJECT_DIR / "state"))
CAPTURE_DIR = Path(os.environ.get("AUCHAN_CAPTURE_DIR", PROJECT_DIR / "captures"))

# Rythme « humain » : délai aléatoire entre deux requêtes, en secondes.
MIN_DELAY = float(os.environ.get("AUCHAN_MIN_DELAY", "0.8"))
MAX_DELAY = float(os.environ.get("AUCHAN_MAX_DELAY", "1.5"))

# Garde-fou : au-delà, il faut --force pour fixer une quantité.
MAX_QTY_PER_LINE = 12

# User-Agent utilisé tant qu'aucun login n'a enregistré celui du vrai Chrome.
DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class Profile:
    """Un profil = une session Auchan (cookies exportés + profil Chrome dédié)."""

    name: str

    @property
    def storage_file(self) -> Path:
        return STATE_DIR / f"{self.name}.storage.json"

    @property
    def meta_file(self) -> Path:
        return STATE_DIR / f"{self.name}.browser.json"

    @property
    def chrome_dir(self) -> Path:
        return STATE_DIR / f"{self.name}.chrome-profile"


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def write_private(path: Path, text: str) -> None:
    """Écrit un fichier lisible par toi seul (0600), de façon atomique."""
    ensure_private_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)

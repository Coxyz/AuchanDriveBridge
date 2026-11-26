"""Chemins, profils et réglages du POC."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

BASE_URL = "https://www.auchan.fr"

PROJECT_DIR = Path(__file__).resolve().parent.parent
STATE_DIR = Path(os.environ.get("AUCHAN_STATE_DIR", PROJECT_DIR / "state"))
CAPTURE_DIR = Path(os.environ.get("AUCHAN_CAPTURE_DIR", PROJECT_DIR / "captures"))

# Rythme « humain » : délai aléatoire entre deux requêtes, en secondes.
MIN_DELAY = float(os.environ.get("AUCHAN_MIN_DELAY", "0.8"))
MAX_DELAY = float(os.environ.get("AUCHAN_MAX_DELAY", "1.5"))

# Auchan accepte plusieurs articles dans un seul POST /cart/update (vérifié le 26/11/2026, docs/API.md §4.4).
CART_BATCH_UPDATE = True

# User-Agent utilisé tant qu'aucun login n'a enregistré celui du vrai Chrome.
DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class Profile:
    """Un profil = une session Auchan (cookies exportés + profil Chrome dédié).

    `root` : dossier des fichiers du profil ; par défaut `STATE_DIR` (lu à chaque accès).
    """

    name: str
    root: Path | None = None

    @property
    def _dir(self) -> Path:
        return self.root if self.root is not None else STATE_DIR

    @property
    def storage_file(self) -> Path:
        return self._dir / f"{self.name}.storage.json"

    @property
    def meta_file(self) -> Path:
        return self._dir / f"{self.name}.browser.json"

    @property
    def db_file(self) -> Path:
        """Base SQLite de l'API (correspondances, tâches, état de la passerelle)."""
        return self._dir / f"{self.name}.db"

    @property
    def chrome_dir(self) -> Path:
        return self._dir / f"{self.name}.chrome-profile"


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def write_private(path: Path, text: str) -> int:
    """Écrit un fichier lisible par toi seul (0600), de façon atomique, même entre processus.

    Temporaire unique dans le même dossier (`mkstemp`, déjà en 0600), `fsync`, puis `os.replace`.
    Renvoie la date de modification (ns) du fichier écrit, lue sur le temporaire juste avant le
    rename (qui la conserve) : aucune écriture d'un autre processus ne peut s'intercaler.
    """
    ensure_private_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
            mtime = os.fstat(f.fileno()).st_mtime_ns
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return mtime

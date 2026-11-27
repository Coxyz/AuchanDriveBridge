"""Chemins, profils et réglages du POC."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .domain.limits import DEFAULT_MAX_CART_CENTS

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
    def lock_file(self) -> Path:
        """Verrou des requêtes vers Auchan, commun à tous les processus du profil (serveur, CLI)."""
        return self._dir / f"{self.name}.lock"

    @property
    def chrome_dir(self) -> Path:
        return self._dir / f"{self.name}.chrome-profile"


MIN_TOKEN_LENGTH = 32
DEFAULT_API_PORT = 8765


def api_profile_name(environ: Mapping[str, str] | None = None) -> str:
    """Profil de l'API : `AUCHAN_API_PROFILE`, sinon `default`.

    Règle commune à `serve` et `unblock` : l'option `--profile` l'emporte, puis cette valeur.
    """
    env = os.environ if environ is None else environ
    return env.get("AUCHAN_API_PROFILE", "").strip() or "default"


@dataclass(frozen=True)
class ApiSettings:
    """Réglages du serveur d'API (`auchan serve`).

    Variables d'environnement lues par `from_env()` :
    - `AUCHAN_API_TOKENS` (obligatoire) : jetons Bearer acceptés, séparés par des virgules, chacun
      d'au moins 32 caractères (un par client : Home Assistant, script…) ;
    - `AUCHAN_API_PROFILE` : profil Auchan utilisé (défaut `default`) ;
    - `AUCHAN_MAX_CART_CENTS` : montant maximal du panier, en centimes (défaut
      `domain.limits.DEFAULT_MAX_CART_CENTS`, soit 300 €).

    Toute valeur invalide lève `ValueError` : le serveur refuse de démarrer.
    """

    tokens: tuple[str, ...] = field(repr=False)  # jamais dans les journaux
    host: str = "127.0.0.1"
    port: int = DEFAULT_API_PORT
    profile: str = "default"
    max_cart_cents: int = DEFAULT_MAX_CART_CENTS

    def __post_init__(self):
        if not self.tokens:
            raise ValueError("aucun jeton d'API : renseigne AUCHAN_API_TOKENS (jetons séparés par des virgules)")
        if any(len(token) < MIN_TOKEN_LENGTH for token in self.tokens):
            raise ValueError(
                f"jeton d'API trop court : {MIN_TOKEN_LENGTH} caractères au moins (ex. `openssl rand -hex 32`)"
            )
        if self.max_cart_cents <= 0:
            raise ValueError("AUCHAN_MAX_CART_CENTS doit être un entier positif (centimes)")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> ApiSettings:
        env = os.environ if environ is None else environ
        tokens = tuple(t.strip() for t in env.get("AUCHAN_API_TOKENS", "").split(",") if t.strip())
        raw_max = env.get("AUCHAN_MAX_CART_CENTS", str(DEFAULT_MAX_CART_CENTS)).strip()
        try:
            max_cart_cents = int(raw_max)
        except ValueError:
            raise ValueError(f"AUCHAN_MAX_CART_CENTS doit être un entier (centimes) : {raw_max!r}") from None
        return cls(
            tokens=tokens,
            profile=api_profile_name(env),
            max_cart_cents=max_cart_cents,
        )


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

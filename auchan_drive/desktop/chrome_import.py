"""Réutilise la connexion Auchan de ton Chrome habituel (macOS), sans te reconnecter.

Ce module lit UNIQUEMENT les cookies Keycloak de compte.auchan.fr (la session « Se souvenir
de moi ») dans la base de cookies de Chrome. Il les déchiffre avec la clé « Chrome Safe
Storage » du trousseau macOS (macOS te demande l'autorisation), puis les écrit dans
state/<profil>.storage.json. Le POC se crée ensuite SA PROPRE session www.auchan.fr par le
SSO silencieux : la session de ton Chrome n'est jamais partagée ni remplacée.

Pourquoi ne pas piloter directement ton Chrome ? D'abord, son profil est verrouillé tant
qu'il tourne. Ensuite, depuis Chrome 136, l'automatisation (remote debugging) est refusée
sur le profil par défaut, pour se protéger du vol de cookies.
"""

from __future__ import annotations

import hashlib
import json
import plistlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import config
from ..domain.errors import AuchanError

CHROME_DIR = Path.home() / "Library/Application Support/Google/Chrome"
CHROME_APP_PLIST = Path("/Applications/Google Chrome.app/Contents/Info.plist")

_HOSTS = ("compte.auchan.fr", ".compte.auchan.fr")
# Seulement la session Keycloak. Ni `connect.sid` (session www de ton Chrome, qu'on ne veut pas
# partager), ni `datadome` (lié à l'empreinte de ton Chrome), ni traqueurs.
_WANTED = re.compile(r"^(KEYCLOAK_.+|KC_.+|AUTH_SESSION_ID.*)$")
_LOGGED_IN = "KEYCLOAK_IDENTITY"
_CHROME_EPOCH_OFFSET = 11_644_473_600  # secondes entre 1601-01-01 (époque Chrome) et 1970-01-01
_SAMESITE = {0: "None", 1: "Lax", 2: "Strict"}


@dataclass
class ChromeProfile:
    directory: str  # ex. "Default", "Profile 1"
    name: str  # nom affiché dans Chrome
    session_cookies: int
    last_access: int


@dataclass
class ImportResult:
    chrome_profile: ChromeProfile
    cookie_names: list[str]
    remember_me: bool


def _profile_names() -> dict[str, str]:
    try:
        local_state = json.loads((CHROME_DIR / "Local State").read_text(encoding="utf-8"))
        return {d: info.get("name", d) for d, info in local_state["profile"]["info_cache"].items()}
    except (OSError, KeyError, ValueError):
        return {}


def _cookie_path(directory: str) -> Path | None:
    # Depuis Chrome 96, la base est dans <profil>/Network/Cookies ; avant, dans <profil>/Cookies.
    for candidate in (CHROME_DIR / directory / "Network" / "Cookies", CHROME_DIR / directory / "Cookies"):
        if candidate.is_file():
            return candidate
    return None


@contextmanager
def _cookie_db(directory: str):
    """Ouvre une COPIE de la base (Chrome la verrouille) avec son journal WAL."""
    src = _cookie_path(directory)
    if src is None:
        raise AuchanError(f"pas de base de cookies dans le profil Chrome « {directory} »")
    with tempfile.TemporaryDirectory(prefix="auchan-cookies-") as tmp:
        for suffix in ("", "-wal", "-shm"):
            part = src.with_name(src.name + suffix)
            if part.exists():
                shutil.copy2(part, Path(tmp) / (src.name + suffix))
        con = sqlite3.connect(Path(tmp) / src.name)
        try:
            yield con
        finally:
            con.close()


def _host_filter() -> tuple[str, tuple[str, ...]]:
    return f"host_key IN ({','.join('?' * len(_HOSTS))})", _HOSTS


def find_profiles() -> list[ChromeProfile]:
    """Les profils Chrome connectés au compte Auchan (cookie KEYCLOAK_IDENTITY)."""
    if not CHROME_DIR.exists():
        raise AuchanError(f"Chrome introuvable ({CHROME_DIR})")
    try:
        directories = sorted(d.name for d in CHROME_DIR.iterdir() if d.is_dir())
    except PermissionError as exc:
        raise AuchanError(
            "lecture du dossier de Chrome refusée par macOS. Lance la commande depuis le Terminal ; "
            "si ça persiste, donne au Terminal l'« Accès complet au disque » (Réglages › "
            "Confidentialité et sécurité)."
        ) from exc
    names = _profile_names()
    found = []
    for directory in directories:
        if _cookie_path(directory) is None:
            continue
        where, args = _host_filter()
        with _cookie_db(directory) as con:
            rows = con.execute(f"SELECT name, last_access_utc FROM cookies WHERE {where}", args).fetchall()
        session = [r for r in rows if _WANTED.match(r[0])]
        if any(name == _LOGGED_IN for name, _ in session):
            found.append(
                ChromeProfile(directory, names.get(directory, directory), len(session), max(r[1] for r in session))
            )
    return sorted(found, key=lambda p: p.last_access, reverse=True)


def _keychain_password() -> bytes:
    result = subprocess.run(
        ["security", "find-generic-password", "-w", "-s", "Chrome Safe Storage", "-a", "Chrome"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AuchanError("accès au trousseau refusé (ou clé « Chrome Safe Storage » introuvable)")
    return result.stdout.strip().encode()


def _decrypt(encrypted: bytes, key: bytes, host: str) -> str:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    if encrypted[:3] != b"v10":
        raise AuchanError(f"format de chiffrement Chrome inconnu ({encrypted[:3]!r})")
    decryptor = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
    plain = decryptor.update(encrypted[3:]) + decryptor.finalize()
    plain = plain[: -plain[-1]]  # retire le bourrage PKCS#7
    digest = hashlib.sha256(host.encode()).digest()
    if plain[:32] == digest:  # Chrome ≥ 130 préfixe la valeur par SHA-256(host_key)
        plain = plain[32:]
    return plain.decode("utf-8")


def chrome_user_agent() -> str:
    """User-Agent « réduit » du Chrome installé (même format que celui envoyé par Chrome)."""
    try:
        with open(CHROME_APP_PLIST, "rb") as f:
            major = plistlib.load(f)["CFBundleShortVersionString"].split(".")[0]
    except (OSError, KeyError, ValueError):
        return config.DEFAULT_UA
    return (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


def _select(chrome_profile: str | None) -> ChromeProfile:
    profiles = find_profiles()
    if chrome_profile:
        match = next((p for p in profiles if chrome_profile in (p.directory, p.name)), None)
        if not match:
            raise AuchanError(f"pas de session auchan.fr dans le profil Chrome « {chrome_profile} »")
        return match
    if not profiles:
        raise AuchanError(
            "aucune connexion Auchan persistante trouvée dans Chrome (cookie KEYCLOAK_IDENTITY). "
            "Connecte-toi sur auchan.fr en cochant « Se souvenir de moi » ; Chrome écrit ses "
            "cookies sur disque toutes les 30 s environ, réessaie ensuite."
        )
    return profiles[0]  # le plus récemment utilisé


def preview(chrome_profile: str | None = None) -> tuple[ChromeProfile, list[ChromeProfile], list[str]]:
    """Ce qui serait importé (noms seulement, sans trousseau ni déchiffrement)."""
    selected = _select(chrome_profile)
    where, args = _host_filter()
    with _cookie_db(selected.directory) as con:
        rows = con.execute(f"SELECT host_key, name FROM cookies WHERE {where}", args).fetchall()
    names = sorted({f"{name} ({host})" for host, name in rows if _WANTED.match(name)})
    return selected, find_profiles(), names


def import_session(profile: config.Profile, chrome_profile: str | None = None) -> ImportResult:
    selected = _select(chrome_profile)
    where, args = _host_filter()
    with _cookie_db(selected.directory) as con:
        rows = con.execute(
            "SELECT host_key, name, value, encrypted_value, path, expires_utc, is_secure, is_httponly, samesite "
            f"FROM cookies WHERE {where}",
            args,
        ).fetchall()
    rows = [r for r in rows if _WANTED.match(r[1])]

    key = hashlib.pbkdf2_hmac("sha1", _keychain_password(), b"saltysalt", 1003, dklen=16)
    cookies = []
    for host, name, value, encrypted, path, expires_utc, secure, httponly, samesite in rows:
        cookies.append(
            {
                "name": name,
                "value": value or _decrypt(encrypted, key, host),
                "domain": host,
                "path": path,
                "expires": expires_utc / 1_000_000 - _CHROME_EPOCH_OFFSET if expires_utc else -1,
                "httpOnly": bool(httponly),
                "secure": bool(secure),
                "sameSite": _SAMESITE.get(samesite, "Lax"),
            }
        )

    config.write_private(profile.storage_file, json.dumps({"cookies": cookies, "origins": []}, indent=1))
    config.write_private(
        profile.meta_file,
        json.dumps(
            {
                "userAgent": chrome_user_agent(),
                "source": f"import Chrome ({selected.name})",
                "savedAt": datetime.now().isoformat(timespec="seconds"),
            },
            indent=1,
        ),
    )
    names = sorted({c["name"] for c in cookies})
    return ImportResult(selected, names, remember_me=any(n.startswith("KEYCLOAK_REMEMBER_ME") for n in names))

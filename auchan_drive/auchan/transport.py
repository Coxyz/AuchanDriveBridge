"""Deux façons d'envoyer exactement les mêmes requêtes à auchan.fr.

- HttpTransport : HTTP pur (httpx) avec les cookies exportés du navigateur. Léger,
  sans navigateur : c'est la cible.
- BrowserTransport : les mêmes requêtes exécutées par fetch() dans un vrai Chrome
  (profil persistant). C'est le plan B si DataDome refuse le HTTP pur.

Le client (client.py) ne sait pas lequel il utilise. Playwright n'est importé que par
BrowserTransport, à sa création : ce module s'importe sans l'extra `desktop`.
"""

from __future__ import annotations

import fcntl  # POSIX : macOS et Linux (Raspberry Pi)
import json
import logging
import os
import random
import re
import sys
import threading
import time
import urllib.parse
from abc import ABC, abstractmethod
from dataclasses import dataclass
from http.cookiejar import Cookie
from typing import Any

import httpx

from .. import config
from ..domain.errors import ApiError, DataDomeChallenge, Interrupted, NetworkError, NotAuthenticated, SchemaChanged

log = logging.getLogger("auchan_drive.transport")


@dataclass
class Response:
    status: int
    headers: dict[str, str]  # clés en minuscules
    text: str
    url: str
    elapsed: float = 0.0

    def json(self) -> Any:
        return json.loads(self.text)


class Pacer:
    """Impose un délai aléatoire entre deux requêtes (rythme humain)."""

    def __init__(self, min_delay: float = config.MIN_DELAY, max_delay: float = config.MAX_DELAY):
        self.min_delay = min_delay
        self.max_delay = max_delay
        self._last = 0.0

    def wait(self, last: float | None = None) -> None:
        """Attend le délai tiré depuis la dernière requête : la nôtre, ou `last` (heure lue dans le
        verrou du profil, celle d'un autre processus comprise).

        L'attente ne dépasse jamais le délai tiré : une heure notée avant un redémarrage de la
        machine (horloge monotone remise à zéro) ne bloque pas.
        """
        delay = random.uniform(self.min_delay, self.max_delay)
        since = self._last if last is None else max(self._last, last)
        remaining = min(since + delay - time.monotonic(), delay)
        if remaining > 0:
            time.sleep(remaining)
        self._last = time.monotonic()


class ProfileLock:
    """Verrou inter-processus d'un profil : `fcntl.flock` sur `<profil>.lock` (0600).

    Tous les processus du même profil (serveur, commandes de la CLI) le prennent autour de l'attente
    du rythme ET de l'envoi : jamais deux requêtes en même temps vers Auchan, et un rythme commun.
    Le fichier garde l'heure du dernier envoi (`time.monotonic`, horloge du système, la même pour
    tous les processus). Un descripteur par prise : `flock` est lié au descripteur ouvert, donc deux
    threads du même processus s'excluent aussi. Fermer le descripteur rend le verrou (même si le
    processus meurt).
    """

    def __init__(self, path):
        self.path = path
        self._fd: int | None = None

    def __enter__(self) -> ProfileLock:
        config.ensure_private_dir(self.path.parent)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        return self

    def __exit__(self, *exc) -> None:
        fd, self._fd = self._fd, None
        if fd is not None:
            os.close(fd)

    def last_sent(self) -> float | None:
        """Heure du dernier envoi notée par un processus du profil, ou None (fichier neuf ou illisible)."""
        assert self._fd is not None, "verrou non pris"
        raw = os.pread(self._fd, 64, 0)
        try:
            return float(raw.decode("ascii").strip())
        except (UnicodeDecodeError, ValueError):
            return None

    def mark_sent(self, moment: float) -> None:
        assert self._fd is not None, "verrou non pris"
        os.ftruncate(self._fd, 0)
        os.pwrite(self._fd, f"{moment:.6f}".encode("ascii"), 0)


_CAPTCHA_URL_RE = re.compile(r"https://[a-z.-]*captcha-delivery\.com[^\"'\s<]*")


def check_datadome(resp: Response) -> None:
    """Lève DataDomeChallenge si la réponse est un blocage DataDome.

    Attention : `x-datadome: protected` est présent sur TOUTES les réponses ; seul un
    403/429 accompagné d'un lien captcha (ou de l'en-tête x-dd-b) est un blocage.
    """
    if resp.status not in (403, 429):
        return
    text = resp.text or ""
    if "x-dd-b" not in resp.headers and "captcha-delivery" not in text and "datadome" not in text.lower():
        return
    url = None
    try:
        url = json.loads(text).get("url")
    except (ValueError, AttributeError):
        match = _CAPTCHA_URL_RE.search(text)
        url = match.group(0) if match else None
    raise DataDomeChallenge(resp.status, url)


def _to_cookiejar(c: dict) -> Cookie:
    """Cookie au format storage_state (Playwright) → cookiejar, en gardant l'expiration."""
    domain = c["domain"]
    expires = c.get("expires")
    return Cookie(
        version=0,
        name=c["name"],
        value=c["value"],
        port=None,
        port_specified=False,
        domain=domain,
        domain_specified=domain.startswith("."),
        domain_initial_dot=domain.startswith("."),
        path=c.get("path") or "/",
        path_specified=True,
        secure=bool(c.get("secure")),
        expires=int(expires) if expires and expires > 0 else None,
        discard=False,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": None} if c.get("httpOnly") else {},
    )


def _load_json(path) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


class Transport(ABC):
    name = "?"

    def __init__(self, profile: config.Profile, verbose: bool = False):
        self.profile = profile
        self.verbose = verbose
        self.pacer = Pacer()
        self.request_count = 0
        self._interrupted = threading.Event()

    def interrupt(self) -> None:
        """Arrêt du service : toute requête qui n'est pas encore partie lève `Interrupted`."""
        self._interrupted.set()

    def _check_interrupted(self, method: str, path: str) -> None:
        if self._interrupted.is_set():
            raise Interrupted(f"{method} {path} : arrêt du service, requête non envoyée")

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        form: dict[str, Any] | None = None,
        accept_json: bool = True,
        follow_redirects: bool = False,
        crest: str | None = None,
    ) -> Response:
        """`crest="wishlist-renderer"` : fragment HTML du site (sinon il répond 404).

        L'attente du rythme et l'envoi se font sous le verrou du profil (`ProfileLock`) : un seul
        envoi à la fois pour tous les processus du profil, au rythme commun. Après `interrupt()`,
        rien ne part : `Interrupted` (vérifié avant et après l'attente du rythme).
        """
        self._check_interrupted(method, path)
        if crest:
            headers = {"Accept": "application/crest", "X-Crest-Renderer": crest, "X-Requested-With": "XMLHttpRequest"}
        else:
            headers = {
                "Accept": "application/json"
                if accept_json
                else "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            }
        if accept_json and not crest:
            # Les appels AJAX du site envoient cet en-tête ; on fait pareil.
            headers["X-Requested-With"] = "XMLHttpRequest"
        body: str | None = None
        if json_body is not None:
            body = json.dumps(json_body, separators=(",", ":"))
            headers["Content-Type"] = "application/json"
        elif form is not None:
            body = urllib.parse.urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        url = config.BASE_URL + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            url = str(httpx.URL(url, params=clean))

        with ProfileLock(self.profile.lock_file) as lock:
            self.pacer.wait(lock.last_sent())
            self._check_interrupted(method, path)
            started = time.monotonic()
            lock.mark_sent(started)
            try:
                resp = self._send(method, url, headers, body, follow_redirects)
            except httpx.TransportError as exc:
                # DNS, connexion, délai dépassé… : passager, distinct d'une réponse d'Auchan.
                raise NetworkError(f"{method} {path} : réseau indisponible ({type(exc).__name__})") from exc
        resp.elapsed = time.monotonic() - started
        self.request_count += 1
        if self.verbose:
            print(f"  [{self.name}] {method} {path} → {resp.status} ({resp.elapsed:.2f} s)", file=sys.stderr)
        check_datadome(resp)
        return resp

    @abstractmethod
    def _send(self, method: str, url: str, headers: dict[str, str], body: str | None, follow_redirects: bool) -> Response: ...

    @abstractmethod
    def get_cookie(self, name: str) -> str | None: ...

    @abstractmethod
    def set_cookie(self, name: str, value: str) -> None: ...

    @abstractmethod
    def save(self) -> None:
        """Persiste les cookies (renouvelés par le serveur) dans state/."""

    @abstractmethod
    def close(self) -> None: ...

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class HttpTransport(Transport):
    """HTTP pur avec les cookies du navigateur (fichier storage_state de Playwright)."""

    name = "http"

    def __init__(self, profile: config.Profile, verbose: bool = False):
        super().__init__(profile, verbose)
        meta = _load_json(profile.meta_file) or {}
        self.client = httpx.Client(
            headers={
                # Même User-Agent que le Chrome qui a fait le login (enregistré par `auchan login`).
                "User-Agent": meta.get("userAgent", config.DEFAULT_UA),
                "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5",
            },
            timeout=20.0,
        )
        self._loaded_mtime: int | None = None  # date de modification (ns) du fichier chargé
        self._load_cookies()

    # ---------- fichier de cookies partagé avec la CLI ----------
    #
    # `import-chrome`, `login` et `refresh` réécrivent le fichier depuis un autre processus pendant
    # que le serveur tourne. Règle : on relit le fichier dès qu'il a changé, et on ne l'écrase jamais
    # s'il a changé depuis notre dernier chargement (ou notre dernière écriture).

    def _file_mtime(self) -> int | None:
        try:
            return os.stat(self.profile.storage_file).st_mtime_ns
        except FileNotFoundError:
            return None

    def _load_cookies(self) -> None:
        mtime = self._file_mtime()
        state = _load_json(self.profile.storage_file) or {}
        self._apply_cookies(state, mtime)

    def _apply_cookies(self, state: dict, mtime: int | None) -> None:
        self.client.cookies.jar.clear()
        for c in state.get("cookies", []):
            self.client.cookies.jar.set_cookie(_to_cookiejar(c))
        self._loaded_mtime = mtime

    def reload_if_changed(self) -> bool:
        """Relit les cookies si le fichier a changé depuis le chargement. Aucune requête réseau.

        « Changé » = date de modification différente de celle de la copie chargée (pas seulement
        plus récente : une restauration d'une ancienne copie compte aussi). Un fichier disparu ne
        vide pas la session en mémoire.
        """
        mtime = self._file_mtime()
        if mtime is None or mtime == self._loaded_mtime:
            return False
        try:
            state = _load_json(self.profile.storage_file) or {}
            if not isinstance(state, dict) or not isinstance(state.get("cookies", []), list):
                raise ValueError("structure inattendue")
        except (ValueError, OSError) as exc:
            # Fichier illisible (écriture à moitié faite par un autre outil…) : on garde la session
            # en mémoire et on note cette date comme vue ; le prochain changement sera relu.
            log.warning("fichier de cookies illisible, ignoré (%s)", type(exc).__name__)
            self._loaded_mtime = mtime
            return False
        self._apply_cookies(state, mtime)
        return True

    def _send(self, method, url, headers, body, follow_redirects):
        r = self.client.request(method, url, headers=headers, content=body, follow_redirects=follow_redirects)
        return Response(r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.text, str(r.url))

    def get_cookie(self, name: str) -> str | None:
        for c in self.client.cookies.jar:
            if c.name == name and c.domain.lstrip(".").endswith("auchan.fr"):
                return c.value
        return None

    def set_cookie(self, name: str, value: str) -> None:
        self.client.cookies.set(name, value, domain=".auchan.fr", path="/")

    def save(self) -> None:
        """Écrit les cookies (atomique, 0600), sauf si le fichier a changé depuis notre copie :
        alors il fait foi, on le relit au lieu de l'écraser."""
        if self.reload_if_changed():
            return
        try:
            state = _load_json(self.profile.storage_file) or {}
        except ValueError:
            state = {}  # fichier illisible : on le remplace par notre copie, valide
        if not isinstance(state, dict):
            state = {}
        state.setdefault("origins", [])
        state["cookies"] = [
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "expires": float(c.expires) if c.expires else -1,
                "httpOnly": bool(c.has_nonstandard_attr("HttpOnly") or c.has_nonstandard_attr("httponly")),
                "secure": bool(c.secure),
                "sameSite": "Lax",
            }
            for c in self.client.cookies.jar
        ]
        # Date prise sur notre propre fichier : notre écriture n'est pas un changement venu d'ailleurs.
        self._loaded_mtime = config.write_private(self.profile.storage_file, json.dumps(state, indent=1))

    def close(self) -> None:
        try:
            self.save()
        finally:
            self.client.close()


_FETCH_JS = """async ({method, url, headers, body}) => {
  const r = await fetch(url, {method, headers, body: body ?? undefined, credentials: 'include', redirect: 'follow'});
  const h = {};
  r.headers.forEach((v, k) => { h[k] = v; });
  return {status: r.status, headers: h, text: await r.text(), url: r.url};
}"""


class BrowserTransport(Transport):
    """Les mêmes requêtes, exécutées par fetch() dans le vrai Chrome du profil."""

    name = "browser"

    def __init__(self, profile: config.Profile, verbose: bool = False, headless: bool = False):
        super().__init__(profile, verbose)
        from ..desktop.browser import open_context, sign_in_with_saved_session

        self._pw, self.context = open_context(profile, headless=headless)
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        # Connecte le Chrome dédié avec les cookies Keycloak du profil (sans mot de passe).
        sign_in_with_saved_session(self.context, self.page, profile)

    def _send(self, method, url, headers, body, follow_redirects):
        d = self.page.evaluate(_FETCH_JS, {"method": method, "url": url, "headers": headers, "body": body})
        return Response(d["status"], d["headers"], d["text"], d["url"])

    def get_cookie(self, name: str) -> str | None:
        for c in self.context.cookies(config.BASE_URL):
            if c["name"] == name:
                return c["value"]
        return None

    def set_cookie(self, name: str, value: str) -> None:
        # Sans date d'expiration, Chrome le traiterait comme un cookie de session (perdu au redémarrage).
        expires = time.time() + 365 * 86400
        self.context.add_cookies(
            [{"name": name, "value": value, "domain": ".auchan.fr", "path": "/", "expires": expires}]
        )

    def save(self) -> None:
        # Le navigateur fait foi : on rafraîchit le fichier utilisé par le transport HTTP.
        config.ensure_private_dir(self.profile.storage_file.parent)
        self.context.storage_state(path=str(self.profile.storage_file))
        os.chmod(self.profile.storage_file, 0o600)

    def close(self) -> None:
        try:
            self.save()
        finally:
            try:
                self.context.close()
            finally:
                self._pw.stop()


def make_transport(kind: str, profile: config.Profile, verbose: bool = False) -> Transport:
    if kind == "browser":
        return BrowserTransport(profile, verbose=verbose)
    return HttpTransport(profile, verbose=verbose)


# ---------- lecture des réponses, communes aux sous-API ----------


def read_json(resp: Response, path: str) -> Any:
    """Corps JSON d'une réponse : 401 → NotAuthenticated, ≥ 400 → ApiError, non JSON → SchemaChanged."""
    if resp.status == 401:
        raise NotAuthenticated(f"{path} : connexion requise (HTTP 401)")
    if resp.status >= 400:
        raise ApiError(resp.status, path, resp.text)
    try:
        return resp.json()
    except ValueError as exc:
        raise SchemaChanged(f"{path} : réponse non JSON ({resp.text[:120]!r})") from exc


def get_page(t: Transport, path: str) -> Response:
    """Page HTML de l'espace client : une redirection hors du site veut dire « pas connecté »."""
    resp = t.request("GET", path, accept_json=False, follow_redirects=True)
    if not resp.url.startswith(config.BASE_URL):
        raise NotAuthenticated(f"{path} : redirigé vers la connexion")
    if resp.status >= 400:
        raise ApiError(resp.status, path, resp.text)
    return resp

"""Transport HTTP vers auchan.fr : httpx, cookies gardés en mémoire, rythme humain, détection DataDome.

Les cookies arrivent de l'appelant (l'entrée de configuration de Home Assistant) et y retournent par
`export_cookies()` : le transport n'écrit aucun fichier. Client synchrone : à appeler hors de la boucle
d'événements (exécuteur), une requête à la fois.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from http.cookiejar import Cookie
from typing import Any

import httpx

from .errors import ApiError, DataDomeChallenge, NetworkError, NotAuthenticated, SchemaChanged

log = logging.getLogger(__name__)

BASE_URL = "https://www.auchan.fr"

# User-Agent envoyé à Auchan quand l'appelant n'en fournit pas.
DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Rythme « humain » : délai aléatoire entre deux requêtes, en secondes.
MIN_DELAY = 0.8
MAX_DELAY = 1.5
# Redirections suivies au plus pour une requête (`follow_redirects=True`).
MAX_REDIRECTS = 10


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
    """Rythme humain : un délai aléatoire entre la FIN d'une réponse et le début de la requête suivante.

    Un même `Pacer` peut servir à plusieurs transports (l'entrée de configuration et les flux de connexion) : son
    verrou couvre l'attente ET l'envoi, donc jamais deux requêtes en même temps parmi eux.
    """

    def __init__(self, min_delay: float = MIN_DELAY, max_delay: float = MAX_DELAY):
        self.min_delay = min_delay
        self.max_delay = max_delay
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        """Attend le délai tiré depuis la fin de la dernière réponse (jamais plus que ce délai)."""
        delay = random.uniform(self.min_delay, self.max_delay)
        remaining = min(self._last + delay - time.monotonic(), delay)
        if remaining > 0:
            time.sleep(remaining)

    @contextmanager
    def turn(self) -> Iterator[None]:
        """Tour de parole d'UNE requête : verrou, attente, envoi (le bloc), puis instant de fin noté."""
        with self._lock:
            self.wait()
            try:
                yield
            finally:
                self._last = time.monotonic()


class _HideAuchanQuery(logging.Filter):
    """Retire la chaîne de requête des URL auchan.fr dans le journal de httpx (« HTTP Request: GET <url> »).

    Le retour de connexion porte le code OIDC et le `state` dans sa requête : ils ne doivent jamais finir dans
    un journal, même si l'utilisateur monte le niveau de `httpx` (Home Assistant le met à WARNING par défaut).
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and any(isinstance(a, httpx.URL) for a in record.args):
            record.args = tuple(
                a.copy_with(query=None) if isinstance(a, httpx.URL) and a.host.endswith("auchan.fr") and a.query else a
                for a in record.args
            )
        return True


_httpx_log = logging.getLogger("httpx")
# Test par nom de classe, pas par `isinstance` : un rechargement du module crée une nouvelle classe, et le filtre
# déjà posé par l'ancienne suffit.
if not any(type(f).__name__ == _HideAuchanQuery.__name__ for f in _httpx_log.filters):
    _httpx_log.addFilter(_HideAuchanQuery())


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
    except ValueError, AttributeError:
        match = _CAPTCHA_URL_RE.search(text)
        url = match.group(0) if match else None
    raise DataDomeChallenge(resp.status, url)


def _to_cookiejar(c: dict) -> Cookie:
    """Cookie `{"name","value","domain","path","expires","secure"}` → cookiejar, en gardant l'expiration.

    `secure` est facultatif (entrées enregistrées avant son ajout : faux par défaut)."""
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


class HttpTransport:
    """HTTP pur (httpx), cookies en mémoire.

    `cookies` : liste au format `export_cookies()` (le champ `httpOnly` du format Playwright est accepté
    en plus, `secure` est facultatif). Aucun fichier : l'appelant persiste lui-même `export_cookies()`.
    Le verrou du `Pacer` couvre le délai de rythme et l'envoi : jamais deux requêtes en même temps, même
    appelé depuis plusieurs threads ou par plusieurs transports qui partagent le même `Pacer`.
    """

    def __init__(self, cookies: list[dict] | None = None, user_agent: str = DEFAULT_UA, pacer: Pacer | None = None):
        # `pacer` d'un transport précédent : le rythme continue d'une session à l'autre (nouveau lien de connexion).
        self.pacer = pacer or Pacer()
        self.client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.5"},
            timeout=20.0,
        )
        for c in cookies or []:
            self.client.cookies.jar.set_cookie(_to_cookiejar(c))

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
        """`crest="slot-renderer"` : fragment HTML du site (sinon il répond 404)."""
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

        url = BASE_URL + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            url = str(httpx.URL(url, params=clean))

        started = time.monotonic()
        r = self._send(method, path, lambda: self.client.request(method, url, headers=headers, content=body))
        # Redirections suivies une par une : chaque étape est une requête, qui attend son tour comme les autres.
        hops = 0
        while follow_redirects and r.next_request is not None:
            hops += 1
            if hops > MAX_REDIRECTS:
                raise ApiError(r.status_code, path, "")
            r = self._send(method, path, partial(self.client.send, r.next_request))
        resp = Response(r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.text, str(r.url))
        resp.elapsed = time.monotonic() - started
        log.debug("%s %s → %s (%.2f s)", method, path, resp.status, resp.elapsed)
        check_datadome(resp)
        return resp

    def _send(self, method: str, path: str, send: Callable[[], httpx.Response]) -> httpx.Response:
        """Une requête HTTP, à son tour (rythme et verrou du `Pacer`), sans suivre de redirection."""
        with self.pacer.turn():
            try:
                r = send()
            except httpx.TransportError as exc:
                # DNS, connexion, délai dépassé… : passager, distinct d'une réponse d'Auchan.
                raise NetworkError(f"{method} {path} : réseau indisponible ({type(exc).__name__})") from exc
            return r

    def get_cookie(self, name: str) -> str | None:
        for c in self.client.cookies.jar:
            if c.name == name and c.domain.lstrip(".").endswith("auchan.fr"):
                return c.value
        return None

    def set_cookie(self, name: str, value: str) -> None:
        self.client.cookies.set(name, value, domain=".auchan.fr", path="/")

    def export_cookies(self) -> list[dict]:
        """Cookies actuels (renouvelés par le site compris), au format accepté par le constructeur.

        Les cookies expirés sont écartés d'abord : ils ne serviraient plus et ne doivent pas être stockés.
        """
        jar = self.client.cookies.jar
        jar.clear_expired_cookies()
        return [
            {
                "name": c.name,
                "value": c.value,
                "domain": c.domain,
                "path": c.path,
                "expires": c.expires,
                "secure": bool(c.secure),
            }
            for c in jar
        ]

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> HttpTransport:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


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
        raise SchemaChanged(f"{path} : réponse non JSON", body=resp.text) from exc


def get_page(t: HttpTransport, path: str) -> Response:
    """Page HTML de l'espace client : une redirection hors du site veut dire « pas connecté »."""
    resp = t.request("GET", path, accept_json=False, follow_redirects=True)
    if urllib.parse.urlsplit(resp.url).hostname != urllib.parse.urlsplit(BASE_URL).hostname:
        raise NotAuthenticated(f"{path} : redirigé vers la connexion")
    if resp.status >= 400:
        raise ApiError(resp.status, path, resp.text)
    return resp

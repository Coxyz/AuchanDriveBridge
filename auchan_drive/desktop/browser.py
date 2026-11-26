"""Tout ce qui a besoin d'un vrai Chrome : connexion manuelle et capture réseau."""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from .. import config
from ..domain.errors import NeedsHuman

# État de session lu depuis une page www.auchan.fr (fetch dans la page, donc mêmes cookies).
_STATE_JS = """async () => {
  const get = async (u) => {
    try {
      const r = await fetch(u, {headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}, credentials: 'include'});
      return r.ok ? await r.json() : {};
    } catch (e) { return {}; }
  };
  const info = await get('/auth/user-info');
  const journey = await get('/journey');
  const ctx = (journey.activeContexts || []).find(c => c.type === 'GROCERY' && c.context);
  const store = ctx ? ((ctx.context.pointOfService || {}).name || ctx.context.seller.id) : null;
  return {authenticated: !!info.authenticated, store, ua: navigator.userAgent};
}"""


def open_context(profile: config.Profile, headless: bool = False):
    """Lance le Chrome installé avec un profil dédié et persistant (cookies conservés)."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright

    config.ensure_private_dir(profile.chrome_dir)
    pw = sync_playwright().start()
    opts = dict(
        user_data_dir=str(profile.chrome_dir),
        headless=headless,
        locale="fr-FR",
        timezone_id="Europe/Paris",
        no_viewport=True,
    )
    try:
        ctx = pw.chromium.launch_persistent_context(channel="chrome", **opts)
    except PlaywrightError:
        print(
            "Google Chrome introuvable : essai avec le Chromium de Playwright "
            "(installe-le avec `uv run playwright install chromium`).",
            file=sys.stderr,
        )
        ctx = pw.chromium.launch_persistent_context(**opts)
    return pw, ctx


_USER_INFO_JS = """async () => {
  try {
    const r = await fetch('/auth/user-info', {headers: {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'}, credentials: 'include'});
    return r.ok ? !!(await r.json()).authenticated : false;
  } catch (e) { return false; }
}"""


def _keycloak_cookies(profile: config.Profile) -> list[dict]:
    try:
        with open(profile.storage_file, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        return []
    cookies = []
    for c in state.get("cookies", []):
        if c["domain"].lstrip(".") != "compte.auchan.fr":
            continue
        item = {k: c[k] for k in ("name", "value", "domain", "path") if k in c}
        item.update(httpOnly=bool(c.get("httpOnly")), secure=bool(c.get("secure")), sameSite=c.get("sameSite") or "Lax")
        if c.get("expires") and c["expires"] > 0:
            item["expires"] = c["expires"]
        cookies.append(item)
    return cookies


def sign_in_with_saved_session(ctx, page, profile: config.Profile) -> bool:
    """Connecte le Chrome dédié sans mot de passe grâce aux cookies Keycloak du profil.

    On copie les cookies de compte.auchan.fr (session « Se souvenir de moi »), puis on passe
    par /auth/login/ : Keycloak reconnaît la session et renvoie aussitôt vers le site, connecté.
    Renvoie True si la page est connectée à la fin.
    """
    page.goto(config.BASE_URL + "/", wait_until="domcontentloaded")
    if page.evaluate(_USER_INFO_JS):
        return True
    cookies = _keycloak_cookies(profile)
    if not cookies:
        return False
    ctx.add_cookies(cookies)
    page.goto(config.BASE_URL + "/auth/login/2F", wait_until="domcontentloaded")
    if not page.url.startswith(config.BASE_URL):
        # Keycloak affiche le formulaire : sa session a expiré, il faut un humain.
        print("La session Keycloak a expiré : connecte-toi dans la fenêtre Chrome.", file=sys.stderr)
        return False
    return bool(page.evaluate(_USER_INFO_JS))


def _auchan_page(ctx):
    return next((p for p in ctx.pages if p.url.startswith(config.BASE_URL)), None)


def _export_storage(ctx, profile: config.Profile) -> None:
    config.ensure_private_dir(profile.storage_file.parent)
    ctx.storage_state(path=str(profile.storage_file))
    os.chmod(profile.storage_file, 0o600)


def login(profile: config.Profile, timeout_s: int = 900) -> dict:
    """Ouvre Chrome, attend que l'humain se connecte et choisisse son drive, puis exporte la session."""
    from playwright.sync_api import Error as PlaywrightError

    pw, ctx = open_context(profile, headless=False)
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(config.BASE_URL + "/", wait_until="domcontentloaded")
        print(
            f"\nChrome est ouvert sur auchan.fr (profil dédié « {profile.name} »).\n"
            "  1. Clique sur « Me connecter » et connecte-toi. Coche « Se souvenir de moi ».\n"
            "  2. Si un code arrive par e-mail, saisis-le.\n"
            "  3. Choisis ton drive (mode retrait).\n"
            "Le script détecte tout seul la connexion puis le drive. Ne ferme pas la fenêtre.\n"
        )
        deadline = time.monotonic() + timeout_s
        last = None
        state = None
        while time.monotonic() < deadline:
            if not ctx.pages:
                raise NeedsHuman("fenêtre fermée avant la fin de la connexion")
            target = _auchan_page(ctx)
            if target is not None:
                try:
                    state = target.evaluate(_STATE_JS)
                except PlaywrightError:
                    state = None  # page en cours de navigation
                if state and (state["authenticated"], state["store"]) != last:
                    last = (state["authenticated"], state["store"])
                    print(
                        f"  connexion : {'oui' if state['authenticated'] else 'pas encore'}"
                        f" | drive : {state['store'] or 'pas encore choisi'}"
                    )
                if state and state["authenticated"] and state["store"]:
                    break
            ctx.pages[0].wait_for_timeout(4000)  # laisse tourner la boucle d'événements de Playwright
        else:
            raise NeedsHuman("délai dépassé : connexion ou choix du drive non terminés")

        config.write_private(
            profile.meta_file,
            json.dumps({"userAgent": state["ua"], "savedAt": datetime.now().isoformat(timespec="seconds")}, indent=1),
        )
        _export_storage(ctx, profile)
        print(f"\nSession exportée dans {profile.storage_file} (droits 600). Tu peux fermer Chrome.")
        return state
    finally:
        try:
            ctx.close()
        except PlaywrightError:
            pass
        pw.stop()


# ---------- capture réseau (découverte des routes connectées) ----------

_CAPTURED_TYPES = {"xhr", "fetch", "document"}
_SKIP_HOSTS = {"dd.ecom.auchan.fr", "cdn.auchan.fr"}
_SKIP_PATH_PREFIXES = ("/tracking/", "/kamino/tracking", "/constructor/", "/csp/", "/static/", "/xch/", "/asset-server/")
_DROP_REQ_HEADERS = {"cookie", "user-agent", "referer", "accept-language", "accept-encoding", "connection", "host", "origin"}
_MASK_REQ_HEADERS = {"authorization", "x-gravitee-api-key", "x-datadome-clientid"}
_KEEP_RESP_HEADERS = {"content-type", "location", "x-datadome", "cache-control"}
_FULL_HTML_PREFIXES = ("/slot/", "/fragment/slot", "/wishlist/", "/client/mes-produits-preferes", "/client/mes-listes")


_SECRET_KEY_RE = re.compile(r"token|password|secret|api[-_]?key", re.I)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
_JSON_SECRET_RE = re.compile(r'("[A-Za-z_]*(?:token|password|secret|api[-_]?key)[A-Za-z_]*"\s*:\s*")[^"]*(")', re.I)
_FORM_SECRET_RE = re.compile(r"((?:^|&)[^=&]*(?:token|password|secret|api[-_]?key)[^=&]*=)[^&]*", re.I)


def redact(text: str | None) -> str | None:
    """Masque jetons, clés et mots de passe avant d'écrire une capture sur disque."""
    if not text:
        return text
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if isinstance(data, (dict, list)):

        def walk(o):
            if isinstance(o, dict):
                return {k: "<masqué>" if _SECRET_KEY_RE.search(k) and isinstance(v, (str, int)) else walk(v) for k, v in o.items()}
            if isinstance(o, list):
                return [walk(x) for x in o]
            return o

        text = json.dumps(walk(data), ensure_ascii=False)
    # Filet de sécurité pour le HTML / JS (ex. window.G.initialAuthInfo) et les formulaires.
    text = _JSON_SECRET_RE.sub(r"\1<masqué>\2", text)
    text = _FORM_SECRET_RE.sub(r"\1<masqué>", text)
    return _JWT_RE.sub("<jwt masqué>", text)


def _record(response) -> dict | None:
    request = response.request
    parts = urlsplit(request.url)
    host = parts.hostname or ""
    if not host.endswith("auchan.fr") or host in _SKIP_HOSTS:
        return None
    if request.resource_type not in _CAPTURED_TYPES or parts.path.startswith(_SKIP_PATH_PREFIXES):
        return None

    req_headers = {}
    for k, v in request.headers.items():
        k = k.lower()
        if k in _DROP_REQ_HEADERS or k.startswith("sec-"):
            continue
        req_headers[k] = "<masqué>" if k in _MASK_REQ_HEADERS else v

    if host == "compte.auchan.fr":
        post_data = "<masqué : page de connexion>" if request.post_data else None
    else:
        post_data = redact(request.post_data or None)
        post_data = post_data[:20000] if post_data else None

    resp_headers = {k: v for k, v in response.headers.items() if k.lower() in _KEEP_RESP_HEADERS}
    body = None
    ctype = resp_headers.get("content-type", "")
    if 200 <= response.status < 300 and host != "compte.auchan.fr":
        try:
            text = redact(response.text())  # masquer AVANT de tronquer (le JSON doit rester entier)
            if "json" in ctype:
                limit = 300_000
            elif parts.path.startswith(_FULL_HTML_PREFIXES):
                limit = 300_000  # pages à analyser plus tard (créneaux, favoris)
            else:
                limit = 3000
            body = text[:limit]
        except Exception:  # redirections, corps déjà libéré…
            body = None
    return {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "method": request.method,
        "url": request.url,
        "type": request.resource_type,
        "status": response.status,
        "request_headers": req_headers,
        "post_data": post_data,
        "response_headers": resp_headers,
        "body": body,
    }


def capture(profile: config.Profile, out: Path | None = None) -> Path:
    """Enregistre les requêtes vers auchan.fr pendant que tu navigues à la main."""
    from playwright.sync_api import Error as PlaywrightError

    config.ensure_private_dir(config.CAPTURE_DIR)
    out = out or config.CAPTURE_DIR / f"{profile.name}-{datetime.now():%Y%m%d-%H%M%S}.jsonl"
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    sink = os.fdopen(fd, "a", encoding="utf-8")
    count = 0

    def on_response(response) -> None:
        nonlocal count
        try:
            rec = _record(response)
        except Exception as exc:  # une capture ratée ne doit pas tout arrêter
            print(f"  (capture ignorée : {exc})", file=sys.stderr)
            return
        if rec:
            sink.write(json.dumps(rec, ensure_ascii=False) + "\n")
            sink.flush()
            count += 1
            print(f"  {rec['status']} {rec['method']} {urlsplit(rec['url']).path}")

    pw, ctx = open_context(profile, headless=False)
    ctx.on("response", on_response)
    try:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        connected = sign_in_with_saved_session(ctx, page, profile)
        print(
            f"\nCapture en cours → {out}\n"
            f"Connexion : {'oui (session du profil réutilisée)' if connected else 'non — connecte-toi dans la fenêtre'}\n"
            "Navigue normalement : créneaux, panier, commandes passées, favoris, fidélité…\n"
            "Ne valide aucune commande et ne réserve aucun créneau.\n"
            "Ferme la fenêtre Chrome (ou Ctrl+C) pour terminer.\n"
        )
        while ctx.pages:
            try:
                ctx.pages[0].wait_for_timeout(1000)
            except PlaywrightError:
                break
    except KeyboardInterrupt:
        pass
    finally:
        try:
            _export_storage(ctx, profile)  # profite de la navigation pour rafraîchir les cookies
            ctx.close()
        except PlaywrightError:
            pass
        pw.stop()
        sink.close()
    print(f"\n{count} requêtes capturées dans {out}")
    return out

"""Capture les pages du site avec un compte jetable et écrit des fixtures anonymisées.

Usage : uv run python scripts/capture_fixtures.py --profile dev --out tests/fixtures

Lecture seule, sauf une chose : le panier du compte jetable est lu avec ses lignes (cart.json), puis
vidé pour capturer le panier vide (cart_empty.json). Une requête à la fois, au rythme de `config`.
Jamais de commande, de paiement ni de créneau. Les données du compte (lues dans /auth/user-info)
ne sont écrites dans aucun fichier : elles servent seulement à construire la table de remplacement.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auchan_drive import config  # noqa: E402
from auchan_drive.auchan.client import AuchanClient  # noqa: E402
from auchan_drive.auchan.transport import Response, make_transport  # noqa: E402
from auchan_drive.domain.errors import AuchanError  # noqa: E402
from auchan_drive.services.cart import CartService  # noqa: E402
from scripts.anonymize import anonymize  # noqa: E402

FAKE_CART_ID = "00000000-0000-4000-8000-000000000001"
_MIN_SECRET_LEN = 4  # en dessous, une valeur n'est pas fiable comme motif de remplacement


def build_secrets(info: dict) -> dict[str, str]:
    """Table de remplacement construite à l'exécution depuis /auth/user-info (jamais écrite)."""
    wanted = {
        "given_name": "Prenom",
        "family_name": "Nom",
        "email": "client@example.com",
        "rcw_id": "RCWID0000",
        "client_id": "CLIENTID0",
        "phone_number": "+33600000000",
        "token": "eyJ.MASQUE.MASQUE",
    }
    secrets: dict[str, str] = {}
    for key, replacement in wanted.items():
        value = info.get(key)
        if isinstance(value, str) and value:
            # Les prénoms et noms courts restent utiles (ils sont dans les pages) ; le reste doit être sérieux.
            if key in ("given_name", "family_name") or len(value) >= _MIN_SECRET_LEN + 2:
                secrets[value] = replacement
    return secrets


def _slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


def journey_secrets(journey: dict) -> dict[str, str]:
    """Lieu du drive choisi (nom, adresse, ville, code postal, téléphone), lu dans /journey à l'exécution.

    Les identifiants techniques (seller id, numéro de magasin) sont publics et restent intacts.
    """
    secrets: dict[str, str] = {}

    def add(value, replacement: str) -> None:
        if not (isinstance(value, str) and len(value) >= 3):
            return
        # Variantes vues sur le site : tirets en espaces, sans le préfixe « Auchan », forme d'URL (slug).
        pairs = [(value, replacement)]
        if value.lower().startswith("auchan ") and replacement.lower().startswith("auchan "):
            pairs.append((value[7:], replacement[7:]))
        pairs += [(v.replace("-", " "), r.replace("-", " ")) for v, r in list(pairs) if "-" in v]
        for v, r in list(pairs):
            secrets[v] = r
            slug, new_slug = _slug(v), _slug(r)
            if len(slug) >= 3 and slug != v.lower():
                secrets[slug] = new_slug

    def address(addr: dict) -> None:
        add(addr.get("zipcode"), "75000")
        add(addr.get("city"), "Ville-Exemple")
        add(addr.get("line1"), "1 rue de l'Exemple")

    address(journey.get("address") or {})
    for active in journey.get("activeContexts") or []:
        pos = (active.get("context") or {}).get("pointOfService") or {}
        name = pos.get("name") or ""
        add(name, "Auchan Hypermarché Exemple" if "hyper" in name.lower() else "Auchan Drive Exemple")
        address(pos.get("address") or {})
        for phone in pos.get("phones") or []:
            add(phone.get("nationalNumber"), "04 00 00 00 00")
    return secrets


def write_synthetic_favorites(out: Path) -> None:
    """Fixtures SYNTHÉTIQUES des favoris (hors ligne), à partir des vignettes de search_lait.html.

    Les favoris viennent des commandes passées : le compte jetable n'en a pas (voir README.md).
    """
    from bs4 import BeautifulSoup

    soup = BeautifulSoup((out / "search_lait.html").read_text(encoding="utf-8"), "html.parser")
    arts: list[str] = []
    seen: set[str] = set()
    for art in soup.select('article[itemtype="http://schema.org/Product"]'):
        if art.get("data-id") and art["data-id"] not in seen:
            seen.add(art["data-id"])
            arts.append(str(art))
        if len(arts) == 4:
            break
    fragment = (
        "<!-- FIXTURE SYNTHETIQUE : vignettes copiées de search_lait.html -->\n"
        '<div class="wishlist-shelves__products">\n' + "\n".join(arts[:3]) + "\n</div>\n"
    )
    page = f"""<!DOCTYPE html>
<!-- FIXTURE SYNTHETIQUE : structure attendue par parse_favorites_page, non capturée sur le site -->
<html lang="fr"><head><title>Mes produits préférés</title></head>
<body><main>
<div class="wishlist-list__container">
  <div class="wishlist-shelves__header">
    <h2 class="wishlist-shelves__title">Produits laitiers</h2>
    <a class="wishlist-shelves__link" href="/produits-laitiers/ca-n10">Voir tout</a>
  </div>
  <div class="wishlist-shelves__products">
{arts[3]}
  </div>
</div>
<div class="wishlist-list__container">
  <div class="wishlist-shelves__header">
    <h2 class="wishlist-shelves__title">Epicerie sucrée</h2>
    <a class="wishlist-shelves__link" href="/epicerie-sucree/ca-n12">Voir tout</a>
  </div>
  <div class="js-favoriteLazy" data-category-id="n12"></div>
</div>
</main></body></html>
"""
    (out / "favorites_fragment.html").write_text(fragment, encoding="utf-8")
    (out / "favorites_page.html").write_text(page, encoding="utf-8")


def _ok(resp: Response, path: str) -> Response:
    if resp.status == 403:
        raise SystemExit(f"BLOQUÉ : 403 sur {path} (DataDome probable) : arrêt immédiat, demander un humain.")
    if resp.status >= 400:
        raise AuchanError(f"{path} : HTTP {resp.status}")
    return resp


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", required=True, help="profil du compte jetable : uniquement « dev »")
    ap.add_argument("--out", default="tests/fixtures", type=Path)
    ap.add_argument("--only", nargs="*", default=None, help="n'écrire que ces fichiers (les autres sont ignorés)")
    args = ap.parse_args()
    if args.profile != "dev":
        print("Refusé : ce script n'accepte que le profil jetable « dev » (il vide son panier).", file=sys.stderr)
        return 1

    t = make_transport("http", config.Profile(args.profile))
    client = AuchanClient(t)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    info = _ok(t.request("GET", "/auth/user-info"), "/auth/user-info")
    info_json = json.loads(info.text)
    if not info_json.get("authenticated"):
        print("Session expirée : `auchan --profile dev refresh` ou reconnexion nécessaire.", file=sys.stderr)
        return 2
    secrets = build_secrets(info_json)
    written: list[str] = []

    def save(name: str, text: str) -> None:
        if args.only is not None and name not in args.only:
            return
        (out / name).write_text(anonymize(text, secrets), encoding="utf-8")
        written.append(name)

    def save_json(name: str, text: str) -> None:
        save(name, json.dumps(json.loads(text), ensure_ascii=False, indent=2) + "\n")

    def page(path: str, **kw) -> str:
        return _ok(t.request("GET", path, accept_json=False, follow_redirects=True, **kw), path).text

    def want(*names: str) -> bool:
        return args.only is None or any(n in args.only for n in names)

    # UUID du panier : remplacé par un UUID factice, le même dans toutes les fixtures.
    secrets[client.cart.get().cart_id] = FAKE_CART_ID
    if want("user_info.json"):
        save_json("user_info.json", info.text)
    journey = _ok(t.request("GET", "/journey"), "/journey")
    secrets.update(journey_secrets(json.loads(journey.text)))
    if want("journey.json"):
        save_json("journey.json", journey.text)

    # Recherche : « lait » reste une page de résultats, « lait demi-écrémé » redirige vers une page rayon (301).
    if want("search_lait.html"):
        save("search_lait.html", page("/recherche", params={"text": "lait"}))
    if want("search_redirect.html"):
        save("search_redirect.html", page("/recherche", params={"text": "lait demi-écrémé"}))

    # Fiche produit : la référence redirige (301) vers /{slug}/pr-{ref}.
    if want("product.html"):
        save("product.html", page("/pr-C1815434"))

    # Panier avec lignes, puis vidé pour la fixture du panier vide.
    if want("cart.json", "cart_empty.json"):
        cart_params = {"consentId": t.get_cookie("lark-consentId")}
        save_json("cart.json", _ok(t.request("GET", "/cart", params=cart_params), "/cart").text)
        cart = client.cart.get()
        for line in cart.lines:
            CartService(client).set_quantity(line.product_id, line.offer_id, 0)
        save_json("cart_empty.json", _ok(t.request("GET", "/cart", params=cart_params), "/cart").text)

    # Favoris : fixtures SYNTHÉTIQUES (les favoris viennent des commandes passées : voir tests/fixtures/README.md).

    # Fidélité et prochain créneau (lecture seule).
    if want("loyalty_infos.html"):
        loyalty = t.request("GET", "/client/accueil/loyalty-infos", crest="customer-renderer")
        save("loyalty_infos.html", _ok(loyalty, "/client/accueil/loyalty-infos").text)
    if want("loyalty_page.html"):
        save("loyalty_page.html", page("/fidelite/accueil"))
    if want("slot_fragment.html"):
        slot = t.request("GET", "/fragment/slot", params={"displayMode": "JOURNEY_BUTTON"}, crest="slot-renderer")
        save("slot_fragment.html", _ok(slot, "/fragment/slot").text)

    write_synthetic_favorites(out)
    for name in written:
        print(f"{name}  {(out / name).stat().st_size} octets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Anonymisation des pages capturées avant de les versionner comme fixtures."""

from __future__ import annotations

import re

_JWT_RE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
# 16 à 19 chiffres : numéros de carte. Les EAN (13) et GTIN (14) doivent rester intacts, ainsi que les
# identifiants de médias du CDN (« A1234567890123456789 ») : pas de lettre ni de chiffre collé.
_DIGITS_RE = re.compile(r"(?<![A-Za-z\d])\d{16,19}(?![A-Za-z\d])")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_RE = re.compile(r"\+33[\s.]?\d(?:[\s.]?\d){8}")


def _secret_pattern(key: str) -> str:
    """Motif d'un secret : mot entier (lettres accentuées comprises), jamais un morceau de mot.

    Un secret d'un seul mot refuse aussi le tiret collé (« btn--jean »), mais un nom composé
    (« Ville-Exemple ») reste trouvé dans une adresse ou un slug.
    """
    body = re.escape(key)
    simple = re.fullmatch(r"\w+", key) is not None
    before = r"(?<![\w-])" if simple else (r"(?<!\w)" if re.match(r"\w", key) else "")
    after = r"(?![\w-])" if simple else (r"(?!\w)" if re.search(r"\w$", key) else "")
    return f"{before}{body}{after}"


def anonymize(text: str, secrets: dict[str, str]) -> str:
    """Remplace les secrets connus puis masque JWT, suites de chiffres, e-mails et téléphones."""
    keys = sorted((k for k in secrets if k), key=len, reverse=True)
    if keys:
        by_lower = {k.lower(): v for k, v in secrets.items() if k}
        pattern = re.compile("|".join(_secret_pattern(k) for k in keys), re.I)

        def repl(m: re.Match[str]) -> str:
            found = m.group(0)
            value = by_lower[found.lower()]
            # Un texte trouvé en MAJUSCULES (ex. un nom de ville) garde des majuscules.
            return value.upper() if found.isupper() and len(found) > 1 and not value.isupper() else value

        text = pattern.sub(repl, text)
    text = _JWT_RE.sub("eyJ.MASQUE.MASQUE", text)
    text = _PHONE_RE.sub("+33600000000", text)
    text = _DIGITS_RE.sub(lambda m: "0" * len(m.group(0)), text)
    # Les valeurs de remplacement choisies par l'appelant (ex. « a@b.c ») restent telles quelles.
    keep = set(secrets.values())
    text = _EMAIL_RE.sub(lambda m: m.group(0) if m.group(0) in keep else "client@example.com", text)
    return text

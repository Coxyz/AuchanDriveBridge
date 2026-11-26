"""Anonymisation des pages capturées avant de les versionner comme fixtures."""

from __future__ import annotations

import re

_JWT_RE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
# 16 à 19 chiffres : numéros de carte. Les EAN (13) et GTIN (14) doivent rester intacts.
_DIGITS_RE = re.compile(r"(?<!\d)\d{16,19}(?!\d)")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_RE = re.compile(r"\+33[\s.]?\d(?:[\s.]?\d){8}")


def anonymize(text: str, secrets: dict[str, str]) -> str:
    """Remplace les secrets connus puis masque JWT, suites de chiffres, e-mails et téléphones."""
    keys = sorted((k for k in secrets if k), key=len, reverse=True)
    if keys:
        by_lower = {k.lower(): v for k, v in secrets.items() if k}
        # Une valeur faite de chiffres seuls ne doit pas être prise au milieu d'un nombre plus long.
        alts = [rf"(?<!\d){re.escape(k)}(?!\d)" if k.isdigit() else re.escape(k) for k in keys]
        pattern = re.compile("|".join(alts), re.I)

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

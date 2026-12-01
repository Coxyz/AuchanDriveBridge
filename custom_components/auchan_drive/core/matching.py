"""Correspondance libellé → produit (fonctions pures, sans I/O).

Un libellé de liste de courses (« Du pain », « 2 laits ») est normalisé, puis comparé mot à mot au nom et à la
marque des produits proposés. La quantité éventuelle n'est pas lue : un nombre seul en tête du libellé (« 2 laits »)
est ignoré, ailleurs il reste un mot comme un autre.
"""

from __future__ import annotations

import re
import unicodedata

from .models import Product

# Articles retirés du libellé (« l' » et « d' » sont détachés du mot qui suit avant).
_ARTICLES = frozenset({"du", "de", "la", "des", "le", "les", "l", "un", "une", "d"})
_ELISION = re.compile(r"\b([ld])['’]")
_LIGATURES = str.maketrans({"œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE"})
_MOTS = re.compile(r"[a-z0-9]+")


def _sans_accents(texte: str) -> str:
    decomposed = unicodedata.normalize("NFKD", texte.translate(_LIGATURES))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _singulier(mot: str) -> str:
    """Pluriel simple en « s » → singulier (« laits » → « lait ») ; les mots courts restent tels quels."""
    return mot[:-1] if len(mot) > 2 and mot.endswith("s") else mot


def _mots(texte: str) -> list[str]:
    """Mots alphanumériques au singulier (« demi-écrémé » → « demi », « ecreme »), pour comparer libellé et produit."""
    return [_singulier(m) for m in _MOTS.findall(_ELISION.sub(r"\1 ", _sans_accents(texte).lower()))]


def _mots_du_libelle(label: str) -> list[str]:
    """Mots d'un libellé de liste de courses : articles retirés, et un nombre seul en tête (« 2 laits ») ignoré."""
    mots = [m for m in _mots(label) if m not in _ARTICLES]
    if mots and mots[0].isdigit():
        mots = mots[1:]
    return mots


def normalize_label(label: str) -> str:
    """Clé d'un libellé : mêmes mots que pour la correspondance (minuscules, sans accents, ligatures ni ponctuation,
    articles et nombre en tête retirés, pluriels simples au singulier), séparés par une espace."""
    return " ".join(_mots_du_libelle(label))


def _score(mots: list[str], product: Product) -> tuple[bool, int] | None:
    """Clé de tri (le nom commence par le 1er mot, longueur du nom) ; None si un mot du libellé manque."""
    nom = _mots(product.name)
    disponibles = set(nom) | set(_mots(product.brand or ""))
    if not all(m in disponibles for m in mots):
        return None
    return (bool(nom) and nom[0] == mots[0], len(product.name))


def candidates(label: str, produits: list[Product]) -> list[Product]:
    """Produits dont le nom ou la marque contient tous les mots du libellé, meilleurs d'abord.

    Meilleurs : le nom commence par le 1er mot du libellé, puis le nom le plus court (tri stable). Libellé vide
    (ou fait seulement d'articles et d'une quantité) → aucun candidat.
    """
    mots = _mots_du_libelle(label)
    if not mots:
        return []
    notes = [(note, p) for p in produits if (note := _score(mots, p)) is not None]
    notes.sort(key=lambda paire: (not paire[0][0], paire[0][1]))
    return [p for _, p in notes]

"""Tests des plafonds de sécurité du domaine."""

from __future__ import annotations

import pytest

from auchan_drive.domain.errors import AuchanError, LimitExceeded
from auchan_drive.domain.limits import (
    DEFAULT_MAX_CART_CENTS,
    MAX_QTY_FORCED,
    MAX_QTY_PER_LINE,
    check_line_quantity,
)


@pytest.mark.parametrize("q", [-1, 13])
def test_quantite_hors_plafond(q):
    with pytest.raises(LimitExceeded):
        check_line_quantity(q)


def test_force_autorise_plus_de_12():
    check_line_quantity(20, force=True)


@pytest.mark.parametrize("q", [0, 1, 12])
def test_quantite_dans_le_plafond(q):
    check_line_quantity(q)


def test_force_jusqu_a_99():
    check_line_quantity(99, force=True)


@pytest.mark.parametrize("q", [100, 1_000_000])
def test_force_ne_depasse_jamais_99(q):
    with pytest.raises(LimitExceeded, match="99"):
        check_line_quantity(q, force=True)


def test_quantite_negative_refusee_meme_avec_force():
    with pytest.raises(LimitExceeded):
        check_line_quantity(-1, force=True)


def test_valeurs_des_plafonds():
    assert MAX_QTY_PER_LINE == 12
    assert MAX_QTY_FORCED == 99
    assert DEFAULT_MAX_CART_CENTS == 30000
    assert issubclass(LimitExceeded, AuchanError)

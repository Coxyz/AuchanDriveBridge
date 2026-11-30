"""Tests du plafond de quantité par ligne."""

from __future__ import annotations

import pytest

from custom_components.auchan_drive.core.errors import AuchanError, LimitExceeded
from custom_components.auchan_drive.core.limits import MAX_QTY_PER_LINE, check_line_quantity


@pytest.mark.parametrize("q", [-1, 13, 99, 1_000_000])
def test_quantite_hors_plafond(q):
    with pytest.raises(LimitExceeded):
        check_line_quantity(q)


@pytest.mark.parametrize("q", [0, 1, 12])
def test_quantite_dans_le_plafond(q):
    check_line_quantity(q)


def test_valeurs_des_plafonds():
    assert MAX_QTY_PER_LINE == 12
    assert issubclass(LimitExceeded, AuchanError)

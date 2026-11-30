"""Tests de `ApiError.code` : code métier Auchan lu dans le corps d'une erreur."""

import pytest

from custom_components.auchan_drive.core.errors import ApiError, SchemaChanged
from custom_components.auchan_drive.core.transport import Response, read_json

MARQUEUR = "MARQUEUR-PERSO"


def test_code_lu_dans_le_champ_json():
    assert ApiError(400, "/cart/update", '{"code":"99006","message":"99001 ailleurs"}').code == "99006"
    assert ApiError(400, "/cart/update", '{"errorCode":99003}').code == "99003"


def test_code_premier_rencontre_dans_le_texte():
    assert ApiError(400, "/cart/update", "erreurs : 99007 puis 99001").code == "99007"


def test_horodatage_contenant_99001_n_est_pas_un_code():
    corps = '{"timestamp":1732199001234,"message":"Internal Server Error"}'
    assert ApiError(500, "/cart/update", corps).code is None


def test_code_inconnu_ou_absent():
    assert ApiError(503, "/cart/update", "Service Unavailable").code is None
    assert ApiError(400, "/cart/update", '{"code":"INTERNAL"}').code is None


def test_le_corps_d_auchan_n_est_jamais_dans_le_message():
    """Le corps (données personnelles possibles) reste dans `.body`, jamais dans `str()`."""
    exc = ApiError(400, "/cart/update", f'{{"code":"99006","client":"{MARQUEUR}"}}')
    assert MARQUEUR not in str(exc) and MARQUEUR not in repr(exc)
    assert MARQUEUR in exc.body
    assert str(exc) == "HTTP 400 sur /cart/update : quantité maximum atteinte pour ce produit (code 99006)"
    assert str(ApiError(500, "/cart", MARQUEUR)) == "HTTP 500 sur /cart"


def test_reponse_non_json_sans_le_corps_dans_le_message():
    with pytest.raises(SchemaChanged) as exc:
        read_json(Response(200, {}, f"<html>{MARQUEUR}</html>", "https://www.auchan.fr/cart"), "/cart")
    assert MARQUEUR not in str(exc.value) and MARQUEUR not in repr(exc.value)
    assert MARQUEUR in exc.value.body
    assert str(exc.value) == "/cart : réponse non JSON"

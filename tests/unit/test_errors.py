"""Tests de `ApiError.code` : code métier Auchan lu dans le corps d'une erreur."""

from auchan_drive.domain.errors import ApiError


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

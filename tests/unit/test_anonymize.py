"""Tests de l'anonymisation des fixtures."""

from scripts.anonymize import anonymize


def test_remplace_les_secrets_connus():
    secrets = {"Jean": "Prenom", "Dupont": "Nom", "jean@exemple.fr": "a@b.c"}
    out = anonymize("Bonjour Jean Dupont, jean@exemple.fr", secrets)
    assert out == "Bonjour Prenom Nom, a@b.c"


def test_masque_jwt_cartes_et_emails():
    out = anonymize("t=eyJhbGciOi.eyJzdWIi.sig carte 1234567890123456 x@y.fr", {})
    assert "eyJhbGciOi" not in out and "1234567890123456" not in out and "x@y.fr" not in out


def test_secrets_insensibles_a_la_casse_et_plus_longs_d_abord():
    out = anonymize("JEAN jeandupont", {"jean": "X", "jeandupont": "Y"})
    assert out == "X Y"


def test_telephone_et_chiffres_de_meme_longueur():
    out = anonymize("tel +33612345678 carte 1234567890123456", {})
    assert "+33600000000" in out and "0000000000000000" in out


def test_ean_et_gtin_restent_intacts():
    out = anonymize("EAN 3428271240029 GTIN 12345678901234 carte 1234567890123456", {})
    assert "3428271240029" in out and "12345678901234" in out and "1234567890123456" not in out


def test_majuscules_conservees_et_nombre_entier_respecte():
    secrets = {"Ville": "Ex-Ville", "12345": "75000"}
    out = anonymize("Ville VILLE 12345 et 3412345123", secrets)
    assert out == "Ex-Ville EX-VILLE 75000 et 3412345123"

"""Tests de l'anonymisation des fixtures."""

from scripts.anonymize import anonymize
from scripts.capture_fixtures import build_secrets, journey_secrets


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


def test_secret_court_ne_touche_pas_les_mots_plus_longs():
    out = anonymize("Jean Jeannette jeans JEAN-Pierre btn--jean", {"Jean": "Prenom"})
    assert out == "Prenom Jeannette jeans JEAN-Pierre btn--jean"


def test_secret_court_ne_touche_pas_les_noms_techniques():
    texte = "desiredQuantity desiredType required sponsored REDUIT reduction btn--ire Ire"
    out = anonymize(texte, {"Ire": "Prenom", "des": "Prenom", "spon": "Prenom", "redu": "Prenom"})
    assert out == "desiredQuantity desiredType required sponsored REDUIT reduction btn--ire Prenom"


def test_mots_accentues_respectes():
    assert anonymize("Zoé Zoéline", {"Zoé": "Prenom"}) == "Prenom Zoéline"


def test_identifiant_media_du_cdn_reste_intact():
    texte = "https://cdn.auchan.fr/media/A1234567890123456789 et B1234567890123456789/ et 1234567890123456"
    out = anonymize(texte, {})
    assert "A1234567890123456789" in out and "B1234567890123456789" in out
    assert "1234567890123456" not in out.replace("A1234567890123456789", "").replace("B1234567890123456789", "")


def test_build_secrets_courts_restent_des_mots_entiers():
    secrets = build_secrets({"given_name": "Ire", "family_name": "Martin", "email": "ire@exemple.fr"})
    out = anonymize("Ire Martin desiredQuantity required martinet", secrets)
    assert out == "Prenom Nom desiredQuantity required martinet"


def test_journey_secrets_remplace_le_lieu_sans_toucher_aux_nombres():
    journey = {
        "address": {"zipcode": "12345", "city": "Ville-Test", "line1": "5 rue du Test"},
        "activeContexts": [
            {"context": {"pointOfService": {"name": "Auchan Drive Test", "address": {"zipcode": "12345"}}}}
        ],
    }
    secrets = journey_secrets(journey)
    out = anonymize("Auchan Drive Test VILLE-TEST 12345 3412345123 Drive Test", secrets)
    assert out == "Auchan Drive Exemple VILLE-EXEMPLE 75000 3412345123 Drive Exemple"

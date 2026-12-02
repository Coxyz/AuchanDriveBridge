"""Action `auchan_drive.detail` : fiche produit (faux client : `catalog.product_reference`, `catalog.detail`)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.auchan_drive.const import DOMAIN
from custom_components.auchan_drive.core.errors import ApiError, DataDomeChallenge, NetworkError, NotAuthenticated
from custom_components.auchan_drive.core.parsing import parse_product

from .test_coordinator import URL_SECRETE, _charge_ok, _flux_reauth

FIXTURES = Path(__file__).parent.parent / "fixtures"
SERVICES = "custom_components.auchan_drive.services"
PRODUIT = "9b713c15-0ae9-40de-b915-9d30e1345874"
URL = "https://www.auchan.fr/prix-bas-filets-de-poulet-blanc/pr-C1163407"


@pytest.fixture
def fiche(auchan):
    auchan.results["product_reference"] = "C1163407"
    auchan.results["detail"] = parse_product((FIXTURES / "product_page.html").read_text(encoding="utf-8"), url=URL)
    return auchan.results["detail"]


async def _detail(hass: HomeAssistant, product_id: str = PRODUIT, **donnees) -> dict:
    return await hass.services.async_call(
        DOMAIN, "detail", {"product_id": product_id, **donnees}, blocking=True, return_response=True
    )


async def test_detail_forme_de_la_reponse(hass: HomeAssistant, auchan, fiche):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    reponse = await _detail(hass)

    # Sans référence : la vignette d'abord (référence), puis la fiche.
    assert auchan.calls == [*avant, "product_reference", "detail"]
    assert auchan.args["product_reference"] == (PRODUIT,)
    assert auchan.args["detail"] == ("C1163407",)
    assert reponse == {
        "product_id": PRODUIT,
        "reference": "C1163407",
        "nom": "Filets de poulet blanc",
        "marque": "PRIX BAS",
        "conditionnement": "600g",
        "prix": 6.89,
        "prix_mesure": "11,48€ / kg",
        "images": ["https://cdn.auchan.fr/media/A0220130528000646937PRIMARY_0x0/B2CD/?width=600&format=jpg"],
        "nutriscore": "A",
        "note": 3.8,
        "avis": 297,
        "description": (
            "Peu calorique, le filet de poulet est aussi naturellement riche en protéines de bonne qualité et pauvre"
            " en gras."
        ),
        "sections": [
            {"titre": "Ingrédients", "lignes": [{"libelle": None, "valeur": "100% POULET"}]},
            {
                "titre": "Informations pratiques",
                "lignes": [
                    {"libelle": "Mode d'emploi", "valeur": "A CONSOMMER CUIT A CŒUR"},
                    {"libelle": "Conditions particulières de conservation", "valeur": "A CONSERVER ENTRE 0°C ET +4°C"},
                ],
            },
            {
                "titre": "Origine",
                "lignes": [
                    {"libelle": "Origine", "valeur": "France"},
                    {"libelle": "Pays de fabrication", "valeur": "France"},
                ],
            },
            {
                "titre": "Nom et nature du produit",
                "lignes": [
                    {
                        "libelle": "Dénomination légale de vente",
                        "valeur": "FILETS DE POULET AUCHAN PRIX BAS PF600G SAT",
                    },
                    {"libelle": "Origine animale", "valeur": "Volaille"},
                ],
            },
        ],
        "nutrition": {
            "base": "100 g",
            "lignes": [
                {"nom": "valeur énergétique (kJ)", "valeur": "422 kJ"},
                {"nom": "valeur énergétique (kcal)", "valeur": "100 kcal"},
                {"nom": "Matières grasses", "valeur": "1 g"},
                {"nom": "dont Acides gras saturés", "valeur": "0,3 g"},
                {"nom": "Glucides", "valeur": "0 g"},
                {"nom": "dont Sucres", "valeur": "0 g"},
                {"nom": "Protéines", "valeur": "22,8 g"},
                {"nom": "Sel", "valeur": "0,12 g"},
            ],
        },
        "ean": "3254566469376",
        "url": URL,
    }
    json.dumps(reponse)  # réponse d'action : sérialisable telle quelle


async def test_detail_avec_reference_une_seule_requete(hass: HomeAssistant, auchan, fiche):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    reponse = await _detail(hass, reference="C1163407")

    assert auchan.calls == [*avant, "detail"]
    assert reponse["nom"] == "Filets de poulet blanc"


async def test_detail_cache_une_heure(hass: HomeAssistant, auchan, fiche):
    await _charge_ok(hass, auchan)
    maintenant = [1000.0]

    with patch(f"{SERVICES}.time.monotonic", side_effect=lambda: maintenant[0]):
        premiere = await _detail(hass)
        avant = list(auchan.calls)

        maintenant[0] += 3599
        assert await _detail(hass) == premiere
        assert await _detail(hass, reference="C1163407") == premiere
        assert auchan.calls == avant  # aucune requête

        maintenant[0] += 2
        await _detail(hass, reference="C1163407")
        assert auchan.calls == [*avant, "detail"]


async def test_detail_reponse_neuve_a_chaque_appel(hass: HomeAssistant, auchan, fiche):
    await _charge_ok(hass, auchan)
    premiere = await _detail(hass)
    premiere["sections"].clear()  # un script qui modifie la réponse ne touche pas au cache

    assert (await _detail(hass))["sections"]


async def test_detail_cache_borne(hass: HomeAssistant, auchan, fiche):
    entry = await _charge_ok(hass, auchan)
    maintenant = [1000.0]

    with patch(f"{SERVICES}.time.monotonic", side_effect=lambda: maintenant[0]):
        for i in range(55):
            maintenant[0] += 1
            await _detail(hass, f"produit-{i}", reference="C1163407")

    fiches = entry.runtime_data.fiches
    assert len(fiches) == 50
    assert "produit-0" not in fiches  # les plus anciennes sortent d'abord
    assert "produit-54" in fiches


async def test_detail_cache_vide_au_dechargement(hass: HomeAssistant, auchan, fiche):
    entry = await _charge_ok(hass, auchan)
    await _detail(hass)
    runtime = entry.runtime_data
    assert runtime.fiches

    assert await hass.config_entries.async_unload(entry.entry_id)

    assert runtime.fiches == {}


async def test_detail_vignette_sans_lien_de_fiche(hass: HomeAssistant, auchan, fiche):
    auchan.results["product_reference"] = None
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await _detail(hass)

    assert info.value.translation_domain == DOMAIN
    assert info.value.translation_key == "produit_introuvable"
    assert auchan.calls == [*avant, "product_reference"]  # pas de fiche demandée


@pytest.mark.parametrize("etape", ["product_reference", "detail"])
async def test_detail_404_produit_introuvable(hass: HomeAssistant, auchan, fiche, etape):
    await _charge_ok(hass, auchan)
    auchan.errors[etape] = ApiError(404, "/x", "introuvable")

    with pytest.raises(HomeAssistantError) as info:
        await _detail(hass)

    assert info.value.translation_key == "produit_introuvable"


async def test_detail_introuvable_non_mis_en_cache(hass: HomeAssistant, auchan, fiche):
    await _charge_ok(hass, auchan)
    auchan.errors_once["detail"] = ApiError(404, "/x", "introuvable")

    with pytest.raises(HomeAssistantError):
        await _detail(hass)
    assert (await _detail(hass))["nom"] == "Filets de poulet blanc"


@pytest.mark.parametrize(
    ("erreur", "cle"),
    [
        (NetworkError("réseau"), "echec_detail"),
        (ApiError(500, "/x", "boom"), "echec_detail"),
        (DataDomeChallenge(403, URL_SECRETE), "bloque"),
        (NotAuthenticated("session"), "session_expiree"),
    ],
)
async def test_detail_erreur_traduite(hass: HomeAssistant, auchan, fiche, erreur, cle):
    entry = await _charge_ok(hass, auchan)
    auchan.errors["detail"] = erreur

    with pytest.raises(HomeAssistantError) as info:
        await _detail(hass, reference="C1163407")
    await hass.async_block_till_done()

    assert info.value.translation_domain == DOMAIN
    assert info.value.translation_key == cle
    assert URL_SECRETE not in str(info.value)
    assert bool(_flux_reauth(hass, entry)) is (cle == "session_expiree")


async def test_detail_bloque_meme_en_cache(hass: HomeAssistant, auchan, fiche):
    entry = await _charge_ok(hass, auchan)
    await _detail(hass)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "blocked": "2026-11-30T00:00:00+00:00"})
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await _detail(hass)

    assert info.value.translation_key == "bloque"
    assert auchan.calls == avant


async def test_detail_session_perdue_meme_en_cache(hass: HomeAssistant, auchan, fiche):
    entry = await _charge_ok(hass, auchan)
    await _detail(hass)
    entry.runtime_data.auth_failed = True
    avant = list(auchan.calls)

    with pytest.raises(HomeAssistantError) as info:
        await _detail(hass)
    await hass.async_block_till_done()

    assert info.value.translation_key == "session_expiree"
    assert _flux_reauth(hass, entry)
    assert auchan.calls == avant


@pytest.mark.parametrize(
    "donnees",
    [
        {"product_id": "../cart"},
        {"product_id": ""},
        {"product_id": PRODUIT, "reference": "c1163407"},
        {"product_id": PRODUIT, "reference": "C1/../x"},
        {"product_id": PRODUIT, "reference": ""},
    ],
)
async def test_detail_parametres_invalides(hass: HomeAssistant, auchan, fiche, donnees):
    await _charge_ok(hass, auchan)
    avant = list(auchan.calls)

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, "detail", donnees, blocking=True, return_response=True)

    assert auchan.calls == avant


def test_traductions_et_description_de_detail():
    from homeassistant.util.yaml import load_yaml

    racine = Path(__file__).parent.parent.parent / "custom_components" / DOMAIN
    champs = {"config_entry_id", "product_id", "reference"}
    assert set(load_yaml(racine / "services.yaml")["detail"]["fields"]) == champs
    for fichier in ("strings.json", "translations/fr.json", "translations/en.json"):
        traductions = json.loads((racine / fichier).read_text(encoding="utf-8"))
        assert {"produit_introuvable", "echec_detail"} <= set(traductions["exceptions"])
        assert set(traductions["services"]["detail"]["fields"]) == champs

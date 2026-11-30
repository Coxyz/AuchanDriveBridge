"""Écran de configuration : connexion par adresse collée et ré-authentification (fonctions du cœur simulées).

Parcours : écran d'accueil sans requête (`user` ou `reauth_confirm`) → validation → lien de connexion et champ de
collage (`paste`) → entrée créée ou mise à jour.
"""

from __future__ import annotations

import itertools
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.auchan_drive.const import CONF_COOKIES, CONF_USER_AGENT, DOMAIN
from custom_components.auchan_drive.coordinator import shared_pacer
from custom_components.auchan_drive.core.auth import LoginError, LoginStart, account_fingerprint
from custom_components.auchan_drive.core.errors import DataDomeChallenge, NetworkError, SchemaChanged
from custom_components.auchan_drive.core.transport import DEFAULT_UA, Pacer

FLOW = "custom_components.auchan_drive.config_flow"

COOKIES = [
    {"name": "connect.sid", "value": "s%3Afaux", "domain": "www.auchan.fr", "path": "/", "expires": 1, "secure": True}
]
# Valeurs personnelles factices : aucune ne doit finir dans l'entrée ni dans un journal.
INFO = {
    "authenticated": True,
    "rcw_id": "rcw-faux-0001",
    "email": "personne@example.invalid",
    "firstName": "Prénom-Factice",
    "lastName": "Nom-Factice",
}
UNIQUE_ID = account_fingerprint(INFO)
COLLE = "https://www.auchan.fr/#state=etat-faux&session_state=ss-faux&code=code-secret-faux"


def _lien(n: int) -> str:
    return f"https://compte.auchan.fr/auth?state=s{n}&response_mode=fragment"


def _debut_lien(n: int) -> LoginStart:
    return LoginStart(authorize_url=_lien(n), state=f"s{n}")


@pytest.fixture
def auchan():
    """Simule le cœur : chaque `HttpTransport` est un faux, chaque `start_login` rend un lien numéroté."""
    transports: list[MagicMock] = []
    numero = itertools.count(1)

    def nouveau_transport(*args, **kwargs):
        t = MagicMock(name=f"transport{len(transports) + 1}")
        t.export_cookies.return_value = [dict(c) for c in COOKIES]
        transports.append(t)
        return t

    with (
        patch(f"{FLOW}.HttpTransport", side_effect=nouveau_transport) as cls,
        patch(f"{FLOW}.start_login", side_effect=lambda t: _debut_lien(next(numero))) as start,
        patch(f"{FLOW}.finish_login", return_value=dict(INFO)) as finish,
        # Le chargement de l'entrée (coordinateurs) est testé à part : ici, aucune lecture d'Auchan.
        patch("custom_components.auchan_drive.async_setup_entry", return_value=True),
    ):
        yield SimpleNamespace(cls=cls, start=start, finish=finish, transports=transports)


async def _accueil(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def _valide(hass: HomeAssistant, result: dict) -> dict:
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    return result


async def _debut(hass: HomeAssistant) -> dict:
    """Écran d'accueil validé → formulaire de collage avec le lien n° 1."""
    result = await _valide(hass, await _accueil(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "paste"
    assert result["description_placeholders"]["url"] == _lien(1)
    return result


async def _colle(hass: HomeAssistant, result: dict, adresse: str = COLLE) -> dict:
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"url": adresse})
    await hass.async_block_till_done()
    return result


def _entree(hass: HomeAssistant, cookies=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Auchan Drive",
        unique_id=UNIQUE_ID,
        data={CONF_COOKIES: cookies or [{**COOKIES[0], "value": "ancien"}], CONF_USER_AGENT: DEFAULT_UA},
    )
    entry.add_to_hass(hass)
    return entry


async def _reauth(hass: HomeAssistant, entry: MockConfigEntry, auchan) -> dict:
    """Ré-auth lancée par HA (aucune requête) puis validée → formulaire de collage."""
    result = await entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    auchan.start.assert_not_called()
    result = await _valide(hass, result)
    assert result["step_id"] == "paste"
    assert result["description_placeholders"]["url"] == _lien(1)
    return result


# ---------- ajout ----------


async def test_accueil_sans_requete(hass: HomeAssistant, auchan):
    await _accueil(hass)
    auchan.cls.assert_not_called()
    auchan.start.assert_not_called()


async def test_flux_complet_cree_l_entree(hass: HomeAssistant, auchan, caplog):
    caplog.set_level(logging.DEBUG)
    result = await _debut(hass)
    transport = auchan.transports[0]
    auchan.cls.assert_called_once_with(user_agent=DEFAULT_UA, pacer=shared_pacer(hass))

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Auchan Drive"
    assert result["data"] == {CONF_COOKIES: COOKIES, CONF_USER_AGENT: DEFAULT_UA}
    assert result["result"].unique_id == UNIQUE_ID
    # Même session du lien à la fin de connexion, puis fermée.
    auchan.finish.assert_called_once()
    session, debut, adresse = auchan.finish.call_args[0]
    assert session is transport
    assert debut.state == "s1"
    assert adresse == COLLE
    transport.close.assert_called_once()
    assert result["result"].state is config_entries.ConfigEntryState.LOADED
    # Rien de personnel ni de secret dans l'entrée ou les journaux.
    stocke = repr(dict(result["result"].data)) + repr(result["result"].unique_id) + result["result"].title
    journaux = "\n".join(r.getMessage() for r in caplog.records)
    for valeur in [*(str(v) for k, v in INFO.items() if k != "authenticated"), "code-secret-faux", "etat-faux"]:
        assert valeur not in stocke
        assert valeur not in journaux


async def test_coller_adresse_code_expire_propose_nouveau_lien(hass: HomeAssistant, auchan):
    result = await _debut(hass)
    auchan.finish.side_effect = [LoginError("code_expire"), dict(INFO)]

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "paste"
    assert result["errors"] == {"base": "code_expire"}
    assert auchan.start.call_count == 2
    assert result["description_placeholders"]["url"] == _lien(2)
    assert len(auchan.transports) == 2
    auchan.transports[0].close.assert_called_once()  # l'ancienne session est fermée

    # Le nouveau lien fonctionne, avec la NOUVELLE session.
    result = await _colle(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert auchan.finish.call_args[0][0] is auchan.transports[1]
    assert auchan.finish.call_args[0][1].state == "s2"


async def test_nouveau_lien_garde_le_rythme(hass: HomeAssistant, auchan):
    """Chaque session de connexion prend le `Pacer` partagé du domaine (celui de l'entrée aussi) : le rythme et le
    verrou valent pour toutes les requêtes vers Auchan."""
    result = await _debut(hass)
    auchan.finish.side_effect = LoginError("code_expire")

    await _colle(hass, result)

    pacers = [appel.kwargs["pacer"] for appel in auchan.cls.call_args_list]
    assert len(pacers) == 2
    assert all(p is shared_pacer(hass) for p in pacers)
    assert isinstance(shared_pacer(hass), Pacer)


@pytest.mark.parametrize(
    ("erreur", "cle"),
    [
        (LoginError("adresse_invalide"), "adresse_invalide"),
        (LoginError("refuse"), "refuse"),
        (SchemaChanged("format changé"), "unknown"),
        (RuntimeError("imprévu"), "unknown"),
    ],
)
async def test_coller_adresse_erreurs_nouveau_lien(hass: HomeAssistant, auchan, erreur, cle):
    result = await _debut(hass)
    auchan.finish.side_effect = erreur

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": cle}
    assert result["description_placeholders"]["url"] == _lien(2)
    auchan.transports[0].close.assert_called_once()


async def test_coller_adresse_invalide(hass: HomeAssistant, auchan):
    result = await _debut(hass)
    auchan.finish.side_effect = LoginError("adresse_invalide")

    result = await _colle(hass, result, "https://www.auchan.fr/")

    assert result["errors"] == {"base": "adresse_invalide"}
    assert result["description_placeholders"]["url"] == _lien(2)


async def test_coller_adresse_lien_different(hass: HomeAssistant, auchan):
    result = await _debut(hass)
    auchan.finish.side_effect = LoginError("lien_different")

    result = await _colle(hass, result)

    assert result["errors"] == {"base": "lien_different"}
    assert result["description_placeholders"]["url"] == _lien(2)


async def test_reseau_indisponible(hass: HomeAssistant, auchan):
    result = await _debut(hass)
    auchan.finish.side_effect = NetworkError("GET /auth/login/2F : réseau indisponible (ConnectError)")

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["description_placeholders"]["url"] == _lien(2)


@pytest.mark.parametrize(
    ("erreur", "cle"),
    [
        (NetworkError("réseau indisponible"), "cannot_connect"),
        (SchemaChanged("x"), "unknown"),
        (KeyError("x"), "unknown"),
    ],
)
async def test_lien_impossible_reste_sur_l_accueil(hass: HomeAssistant, auchan, erreur, cle):
    """Pas de lien : l'accueil revient avec l'erreur, le flux continue ; la validation suivante réessaie."""
    auchan.start.side_effect = [erreur, _debut_lien(7)]
    result = await _valide(hass, await _accueil(hass))

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": cle}
    auchan.transports[0].close.assert_called_once()

    result = await _valide(hass, result)
    assert result["step_id"] == "paste"
    assert result["description_placeholders"]["url"] == _lien(7)
    assert auchan.cls.call_args_list[1].kwargs["pacer"] is shared_pacer(hass)


async def test_erreur_puis_lien_impossible_revient_a_l_accueil(hass: HomeAssistant, auchan):
    result = await _debut(hass)
    auchan.finish.side_effect = LoginError("code_expire")
    auchan.start.side_effect = NetworkError("réseau indisponible")

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "cannot_connect"}
    for t in auchan.transports:
        t.close.assert_called_once()


async def test_datadome_arrete_sans_nouvelle_requete(hass: HomeAssistant, auchan):
    result = await _debut(hass)
    auchan.finish.side_effect = DataDomeChallenge(403, None)

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "blocked"
    assert auchan.start.call_count == 1  # pas de nouveau lien : plus aucune requête
    auchan.transports[0].close.assert_called_once()


async def test_datadome_au_lien(hass: HomeAssistant, auchan):
    auchan.start.side_effect = DataDomeChallenge(403, None)

    result = await _valide(hass, await _accueil(hass))

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "blocked"
    auchan.transports[0].close.assert_called_once()


async def test_export_cookies_en_echec(hass: HomeAssistant, auchan, caplog):
    result = await _debut(hass)
    auchan.transports[0].export_cookies.side_effect = RuntimeError("valeur-secrete-du-cookie")

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unknown"
    assert "valeur-secrete-du-cookie" not in caplog.text
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_fenetre_fermee_ferme_la_session(hass: HomeAssistant, auchan):
    result = await _debut(hass)

    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()

    auchan.transports[0].close.assert_called_once()
    auchan.finish.assert_not_called()


async def test_compte_deja_configure(hass: HomeAssistant, auchan):
    _entree(hass)
    result = await _debut(hass)

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    auchan.transports[0].close.assert_called_once()
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_compte_deja_configure_rafraichit_ses_cookies(hass: HomeAssistant, auchan):
    """Ajouter de nouveau le même compte : pas de doublon, ses cookies sont remplacés et l'entrée rechargée."""
    entry = _entree(hass)
    with (
        patch("custom_components.auchan_drive.async_setup_entry", return_value=True) as setup,
        patch("custom_components.auchan_drive.async_unload_entry", return_value=True),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert setup.call_count == 1

        result = await _colle(hass, await _debut(hass))
        await hass.async_block_till_done()

        assert setup.call_count == 2  # rechargée avec les nouveaux cookies
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_COOKIES] == COOKIES
    assert entry.data[CONF_USER_AGENT] == DEFAULT_UA
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


# ---------- ré-authentification ----------


async def test_reauth_lancement_sans_requete(hass: HomeAssistant, auchan):
    """HA lance la ré-auth seul : l'invite doit apparaître, sans aucune requête vers Auchan."""
    entry = _entree(hass)

    result = await entry.start_reauth_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    auchan.cls.assert_not_called()
    auchan.start.assert_not_called()


async def test_reauth_reseau_indisponible_apres_validation(hass: HomeAssistant, auchan):
    entry = _entree(hass)
    result = await entry.start_reauth_flow(hass)
    auchan.start.side_effect = NetworkError("réseau indisponible")

    result = await _valide(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "cannot_connect"}
    assert hass.config_entries.flow.async_get(result["flow_id"])  # le flux continue


async def test_reauth_meme_compte_met_a_jour_les_cookies(hass: HomeAssistant, auchan):
    entry = _entree(hass)
    result = await _reauth(hass, entry, auchan)

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == {CONF_COOKIES: COOKIES, CONF_USER_AGENT: DEFAULT_UA}
    assert entry.unique_id == UNIQUE_ID
    auchan.transports[0].close.assert_called_once()


async def test_reauth_autre_compte_refuse(hass: HomeAssistant, auchan):
    entry = _entree(hass)
    avant = dict(entry.data)
    result = await _reauth(hass, entry, auchan)
    auchan.finish.return_value = {**INFO, "rcw_id": "rcw-autre-compte"}

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert dict(entry.data) == avant
    assert entry.unique_id == UNIQUE_ID
    auchan.transports[0].close.assert_called_once()


async def test_reauth_code_expire_propose_nouveau_lien(hass: HomeAssistant, auchan):
    entry = _entree(hass)
    result = await _reauth(hass, entry, auchan)
    auchan.finish.side_effect = LoginError("code_expire")

    result = await _colle(hass, result)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "paste"
    assert result["errors"] == {"base": "code_expire"}
    assert result["description_placeholders"]["url"] == _lien(2)


async def test_reauth_lien_impossible_apres_erreur_revient_a_l_accueil_reauth(hass: HomeAssistant, auchan):
    entry = _entree(hass)
    result = await _reauth(hass, entry, auchan)
    auchan.finish.side_effect = LoginError("code_expire")
    auchan.start.side_effect = NetworkError("réseau indisponible")

    result = await _colle(hass, result)

    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "cannot_connect"}

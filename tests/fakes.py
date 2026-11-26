"""Doublures de test : client HTTP branché sur un profil temporaire (réponses fournies par respx)."""

from __future__ import annotations

from pathlib import Path

from auchan_drive import config
from auchan_drive.client import AuchanClient
from auchan_drive.transport import HttpTransport


class TmpProfile(config.Profile):
    """Profil dont les fichiers vivent dans un dossier temporaire, quel que soit `config.STATE_DIR`."""

    def __new__(cls, name: str, root: Path):
        obj = super().__new__(cls)
        object.__setattr__(obj, "name", name)
        object.__setattr__(obj, "_root", root)
        return obj

    def __init__(self, name: str, root: Path):  # les champs sont posés dans __new__
        pass

    @property
    def storage_file(self) -> Path:
        return self._root / f"{self.name}.storage.json"

    @property
    def meta_file(self) -> Path:
        return self._root / f"{self.name}.browser.json"

    @property
    def chrome_dir(self) -> Path:
        return self._root / f"{self.name}.chrome-profile"


def make_http_client(tmp_path: Path, name: str = "test", *, avec_meta: bool = False) -> AuchanClient:
    """`AuchanClient` sur un `HttpTransport` temporaire, sans délai entre requêtes.

    `avec_meta=True` crée le fichier `<profil>.browser.json` (profil « déjà connecté »).
    """
    profile = TmpProfile(name, tmp_path)
    if avec_meta:
        profile.meta_file.write_text("{}", encoding="utf-8")
    transport = HttpTransport(profile)
    transport.pacer.min_delay = 0.0
    transport.pacer.max_delay = 0.0
    return AuchanClient(transport)

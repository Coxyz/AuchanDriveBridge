"""Fixtures communes des tests."""

from pathlib import Path

import pytest

from custom_components.auchan_drive.core.transport import Pacer
from tests.fakes import mock_site  # noqa: F401  (fixture partagée)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def sans_delai(request, monkeypatch):
    """Aucun test n'attend le rythme humain entre deux requêtes (elles sont toutes simulées).

    Un test marqué `@pytest.mark.rythme_reel` garde la vraie `Pacer.wait` (tests du rythme lui-même).
    """
    if request.node.get_closest_marker("rythme_reel") is None:
        monkeypatch.setattr(Pacer, "wait", lambda self, *args, **kwargs: None)


@pytest.fixture
def fixtures_dir() -> Path:
    """Dossier des pages HTML et JSON anonymisées."""
    return FIXTURES_DIR


@pytest.fixture
def load_fixture(fixtures_dir: Path):
    """Renvoie le contenu texte d'une fixture, par son nom."""

    def _load(name: str) -> str:
        return (fixtures_dir / name).read_text(encoding="utf-8")

    return _load

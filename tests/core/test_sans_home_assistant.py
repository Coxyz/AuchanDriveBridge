"""Invariant : aucun module de `core/` n'importe Home Assistant.

`core` est importé comme paquet racine (`import core`), avec tous ses sous-modules. Le paquet de l'intégration
(`custom_components.auchan_drive`, donc aussi `custom_components.auchan_drive.core` par ce chemin) importe Home
Assistant, ce qui est normal pour une intégration.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

INTEGRATION = Path(__file__).parent.parent.parent / "custom_components" / "auchan_drive"

# Processus neuf : `homeassistant` y est introuvable ; `core` est importé comme paquet racine (`import core`), donc
# sans passer par `custom_components/auchan_drive/__init__.py`.
_SCRIPT = """
import importlib.abc, pkgutil, sys

class SansHomeAssistant(importlib.abc.MetaPathFinder):
    def find_spec(self, nom, chemin=None, cible=None):
        if nom == "homeassistant" or nom.startswith("homeassistant."):
            raise ImportError(f"interdit : {nom}")
        return None

sys.meta_path.insert(0, SansHomeAssistant())
sys.path.insert(0, sys.argv[1])
import core
for module in pkgutil.walk_packages(core.__path__, "core."):
    __import__(module.name)
assert not [m for m in sys.modules if m.split(".")[0] == "homeassistant"]
print("ok")
"""


def test_core_importable_sans_home_assistant():
    resultat = subprocess.run(
        [sys.executable, "-c", _SCRIPT, str(INTEGRATION)], capture_output=True, text=True, check=False
    )

    assert resultat.returncode == 0, resultat.stderr
    assert resultat.stdout.strip() == "ok"

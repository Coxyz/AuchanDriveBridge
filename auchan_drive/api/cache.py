"""Cache mémoire à durée de vie, propre à une instance de l'application.

Une entrée périmée n'est pas effacée : elle sert de secours (`stale: true`) quand la passerelle est
indisponible. Le nombre d'entrées est borné (les plus anciennes partent en premier).

Génération : chaque `invalidate` l'incrémente. Une lecture note la génération AVANT d'appeler Auchan
et la passe à `set` : si une invalidation est arrivée entre-temps (tâche d'écriture terminée), la
valeur lue, peut-être antérieure à l'écriture, n'est pas mise en cache.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

# Durées de vie, en secondes (spec §7.2).
TTL_SEARCH = 600.0
TTL_PRODUCT = 3600.0
TTL_CART = 60.0
TTL_FAVORITES = 3600.0
TTL_LOYALTY = 3600.0
TTL_SLOT = 900.0


class TTLCache:
    def __init__(self, *, clock: Callable[[], float] = time.monotonic, max_entries: int = 512):
        self._clock = clock
        self._max = max_entries
        self._data: OrderedDict[str, tuple[Any, float]] = OrderedDict()
        self._lock = threading.Lock()
        self._generation = 0

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def get(self, key: str) -> tuple[Any, bool] | None:
        """`(valeur, fraîche)` ou None si la clé est absente."""
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            value, expires = entry
            return value, self._clock() < expires

    def set(self, key: str, value: Any, ttl: float, *, generation: int | None = None) -> bool:
        """Met en cache ; avec `generation`, seulement si aucune invalidation n'a eu lieu depuis.

        Renvoie True si la valeur a été enregistrée.
        """
        with self._lock:
            if generation is not None and generation != self._generation:
                return False
            self._data.pop(key, None)
            self._data[key] = (value, self._clock() + ttl)
            while len(self._data) > self._max:
                self._data.popitem(last=False)
            return True

    def invalidate(self, prefix: str = "") -> None:
        """Retire les clés qui commencent par `prefix` (toutes par défaut) et change de génération."""
        with self._lock:
            self._generation += 1
            for key in [k for k in self._data if k.startswith(prefix)]:
                del self._data[key]

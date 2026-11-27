"""Passerelle unique vers Auchan : un seul client, un seul verrou, un seul thread worker.

- Les lectures de l'API appellent `read(fn)` (depuis le pool de threads de FastAPI) ; les écritures
  sont des tâches enregistrées dans SQLite (`submit`) et exécutées par le thread worker. Lectures et
  worker prennent le MÊME verrou : jamais deux requêtes vers Auchan en même temps.
- Le verrou est équitable (premier arrivé, premier servi) : une rafale de lectures ne peut pas
  affamer le worker, ni l'inverse. Le worker ne garde pas le verrou quand il attend du travail.
- États : `ok` ; `waiting_human` (session expirée : aucune requête vers Auchan tant que le fichier de
  cookies n'a pas changé) ; `blocked` (DataDome : persistant en base, levé seulement par
  `auchan unblock` puis un redémarrage).

Les journaux (logger `auchan_drive.worker`) ne contiennent ni libellé, ni produit, ni cookie.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from .domain.errors import (
    CART_ERROR_CODES,
    ApiError,
    AuchanError,
    DataDomeChallenge,
    Interrupted,
    NetworkError,
    NotAuthenticated,
    SchemaChanged,
)
from .domain.limits import check_line_quantity
from .domain.models import Cart
from .domain.sync import ItemStatus, PlannedItem, WantedItem
from .services.cart import CartService
from .services.mapping import Candidate, find_candidates
from .storage.db import Database, iso, utc_now
from .storage.jobs import Job, JobRepo, JobStatus
from .storage.mappings import MappingRepo
from .storage.state import BLOCKED_KEY, StateRepo

if TYPE_CHECKING:
    from .auchan.client import AuchanClient

log = logging.getLogger("auchan_drive.worker")

T = TypeVar("T")

JobKind = Literal["set_item", "sync"]
KINDS: tuple[str, ...] = ("set_item", "sync")

LAST_SUCCESS_KEY = "last_success"
BLOCKED_JOB_ERROR = "bloqué par l'anti-bot, à renvoyer"

# Exécutions au plus d'une tâche qui tombe sur une erreur passagère (session refusée, réseau) ;
# à la dernière, elle passe `failed` au lieu de repartir en file (pas de boucle sans fin).
MAX_ATTEMPTS = 3

# Recherches de candidats au plus par synchro (une par article sans correspondance) : une longue
# liste ne garde pas le verrou des minutes. Au-delà : `candidates: []`, `reason="candidats_non_cherches"`.
MAX_CANDIDATE_SEARCHES = 10
NOT_SEARCHED_REASON = "candidats_non_cherches"

# États après lesquels la tâche ne tournera plus d'elle-même : `on_job_done` est appelé.
DONE_STATUSES = (JobStatus.DONE, JobStatus.NEEDS_CHOICE, JobStatus.FAILED, JobStatus.BLOCKED)


class GatewayState(StrEnum):
    OK = "ok"
    WAITING_HUMAN = "waiting_human"
    BLOCKED = "blocked"


class GatewayUnavailable(AuchanError):
    """La passerelle refuse d'appeler Auchan : session à refaire (`waiting_human`) ou DataDome (`blocked`)."""

    def __init__(self, state: GatewayState, detail: str | None = None):
        self.state = state
        messages = {
            GatewayState.WAITING_HUMAN: "Session Auchan expirée : relance `auchan import-chrome` ou `auchan login`.",
            GatewayState.BLOCKED: "Bloqué par DataDome : résous le challenge à la main, puis `auchan unblock` "
            "et redémarre le service.",
        }
        super().__init__(detail or messages.get(state, str(state)))


class GatewayBusy(AuchanError):
    """Verrou de la passerelle occupé au-delà du délai demandé (une tâche longue tourne)."""

    def __init__(self):
        super().__init__("Passerelle occupée par une tâche en cours : réessaie dans quelques secondes.")


class _FairLock:
    """Verrou à tickets : servi dans l'ordre d'arrivée (pas de famine). Non réentrant.

    `acquire(timeout)` peut abandonner : son ticket est alors sauté au prochain `release`.
    """

    def __init__(self):
        self._cond = threading.Condition(threading.Lock())
        self._next = 0
        self._serving = 0
        self._abandoned: set[int] = set()

    def acquire(self, timeout: float | None = None) -> bool:
        with self._cond:
            ticket = self._next
            self._next += 1
            deadline = None if timeout is None else time.monotonic() + timeout
            while self._serving != ticket:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    self._abandoned.add(ticket)
                    return False
                self._cond.wait(remaining)
            return True

    def release(self) -> None:
        with self._cond:
            self._serving += 1
            while self._serving in self._abandoned:
                self._abandoned.discard(self._serving)
                self._serving += 1
            self._cond.notify_all()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()


def _quantity(cart: Cart, product_id: str | None) -> int:
    """Quantité de la ligne : max(desired, actual), comme la synchro ; 0 si absente."""
    line = cart.line_for(product_id) if product_id else None
    return max(line.desired, line.actual) if line is not None else 0


def _job_error(exc: AuchanError) -> str:
    """Champ `error` d'une tâche : texte écrit par nous, jamais un extrait de réponse d'Auchan.

    `str()` de nos erreurs ne contient que nos textes (le corps d'une réponse reste dans `.body`).
    """
    if isinstance(exc, ApiError):
        return f"Auchan a répondu {exc}"
    if isinstance(exc, SchemaChanged):
        return f"réponse d'Auchan inattendue, le site a peut-être changé ({exc})"
    return str(exc)


def _refused_by_auchan(item: PlannedItem) -> bool:
    """`unavailable` avec un code métier Auchan (rupture, offre changée) — pas une panne serveur."""
    return item.status is ItemStatus.UNAVAILABLE and item.reason in CART_ERROR_CODES


class AuchanGateway:
    """Propriétaire du seul `AuchanClient` du processus.

    `client_factory` est appelée une fois, sous le verrou, au premier besoin (jamais si la passerelle
    démarre `blocked`). `poll_interval` : attente maximale du worker entre deux regards sur la file
    (et sur le fichier de cookies en `waiting_human`) ; `submit` le réveille aussitôt.

    `on_job_done(job)` : appelé après chaque tâche arrivée à un état final (`done`, `needs_choice`,
    `failed`, ou `blocked` : une synchro a pu écrire avant le blocage), HORS du verrou ; ses
    exceptions sont journalisées et avalées. L'API s'en sert pour invalider le cache du panier.
    """

    def __init__(
        self,
        client_factory: Callable[[], AuchanClient],
        db: Database,
        *,
        max_cart_cents: int,
        poll_interval: float = 2.0,
        on_job_done: Callable[[Job], None] | None = None,
    ):
        self._factory = client_factory
        self.on_job_done = on_job_done
        self._client: AuchanClient | None = None
        self._service: CartService | None = None
        self.max_cart_cents = max_cart_cents
        self._poll_interval = poll_interval
        self._jobs = JobRepo(db)
        self._mappings = MappingRepo(db)
        self._states = StateRepo(db)
        self._lock = _FairLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._needs_ensure = True  # session à vérifier avant le prochain appel (premier usage, cookies relus)

        self.state = GatewayState.BLOCKED if self._states.get(BLOCKED_KEY) is not None else GatewayState.OK
        saved = self._states.get(LAST_SUCCESS_KEY)
        self.last_success: datetime | None = datetime.fromisoformat(saved) if saved else None
        if self.state is GatewayState.BLOCKED:
            log.warning("passerelle bloquée (DataDome) au démarrage : `auchan unblock` puis redémarrage")

    # ---------- API publique ----------

    @property
    def jobs(self) -> JobRepo:
        """Lecture des tâches (`GET /jobs/{id}`) : SQLite seulement, jamais Auchan."""
        return self._jobs

    @property
    def mappings(self) -> MappingRepo:
        """Table libellé → produit (`/mappings`) : SQLite seulement, jamais Auchan."""
        return self._mappings

    def read(self, fn: Callable[[AuchanClient], T], *, lock_timeout: float | None = None) -> T:
        """Exécute `fn(client)` sous le verrou. Ne pas rappeler `read` depuis `fn` (verrou non réentrant).

        `lock_timeout` : attente maximale du verrou, sinon `GatewayBusy` (sans appeler `fn`).

        `GatewayUnavailable` si la passerelle est `blocked` ou `waiting_human` (sans appeler `fn`), ou
        si `fn` tombe sur DataDome (→ `blocked`, persisté) ou une session expirée (→ `waiting_human`).
        Les autres erreurs de `fn` remontent telles quelles (`NetworkError` comprise : passagère, la
        passerelle reste `ok`).
        """
        if not self._lock.acquire(lock_timeout):
            raise GatewayBusy()
        try:
            return self._read_locked(fn)
        finally:
            self._lock.release()

    def _read_locked(self, fn: Callable[[AuchanClient], T]) -> T:
        if self.state is GatewayState.BLOCKED:
            raise GatewayUnavailable(GatewayState.BLOCKED)
        client = self._get_client()
        self._reload_cookies(client)
        if self.state is GatewayState.WAITING_HUMAN:
            if self._needs_ensure:
                self._wake.set()  # cookies relus : le worker revérifie la session sans attendre
            raise GatewayUnavailable(GatewayState.WAITING_HUMAN)
        try:
            if self._needs_ensure:
                self._ensure(client)
            value = fn(client)
        except DataDomeChallenge as exc:
            self._block(exc)
            raise GatewayUnavailable(GatewayState.BLOCKED) from exc
        except NotAuthenticated as exc:
            self._waiting_human()
            raise GatewayUnavailable(GatewayState.WAITING_HUMAN) from exc
        self._success(client)
        return value

    def submit(self, kind: JobKind, payload: dict, idempotency_key: str | None) -> Job:
        """Enregistre une tâche `queued` et réveille le worker. Ne prend pas le verrou d'Auchan.

        `set_item` : `{"product_id", "offer_id", "quantity", "force"}` (plafond vérifié ici :
        `LimitExceeded`). `sync` : `{"items": [{"label", "quantity"}]}`. Même clé + même corps →
        même tâche ; même clé + autre corps → `IdempotencyConflict`. Refusé si `blocked` : une tâche
        ne doit pas s'exécuter des jours plus tard, après le déblocage.
        """
        if kind not in KINDS:
            raise ValueError(f"type de tâche inconnu : {kind!r}")
        if self.state is GatewayState.BLOCKED:
            raise GatewayUnavailable(GatewayState.BLOCKED)
        if kind == "set_item":
            check_line_quantity(payload["quantity"], force=bool(payload.get("force", False)))
        job, created = self._jobs.create(kind, payload, idempotency_key)
        if created:
            log.info("tâche %s (%s) en file", job.id, kind)
        self._wake.set()
        return job

    def run_once(self) -> Job | None:
        """Exécute la plus ancienne tâche `queued` ; renvoie son état final, ou None si rien n'a tourné.

        En `waiting_human`, ne fait rien (aucune requête) tant que le fichier de cookies n'a pas changé.
        Une tâche arrivée à un état final déclenche `on_job_done`, une fois le verrou rendu.
        """
        job = self._run_once_locked()
        if job is not None and job.status in DONE_STATUSES:
            self._notify_done(job)
        return job

    def _notify_done(self, job: Job) -> None:
        callback = self.on_job_done
        if callback is None:
            return
        try:
            callback(job)
        except Exception:
            log.exception("rappel de fin de tâche %s en erreur (ignorée)", job.id)

    def _run_once_locked(self) -> Job | None:
        with self._lock:
            if self.state is GatewayState.BLOCKED:
                return None
            client = self._get_client()
            self._reload_cookies(client)
            if self.state is GatewayState.WAITING_HUMAN and not self._needs_ensure:
                return None
            job = self._jobs.next_queued()
            if job is None:
                if self.state is GatewayState.WAITING_HUMAN:
                    # Cookies relus après une action humaine : on revérifie la session tout de suite
                    # (une requête), pour que les lectures repartent sans attendre une tâche.
                    self._check(client)
                return None
            return self._run(client, job)

    def check_session(self, *, lock_timeout: float | None = None) -> GatewayState:
        """Pour `GET /health?check=1` : vérifie la session auprès d'Auchan, sauf si `blocked`, ou si
        `waiting_human` avec un fichier de cookies inchangé (alors aucune requête).

        Verrou occupé au-delà de `lock_timeout` : renvoie l'état courant, sans vérifier.
        """
        if not self._lock.acquire(lock_timeout):
            return self.state
        try:
            if self.state is GatewayState.BLOCKED:
                return self.state
            client = self._get_client()
            self._reload_cookies(client)
            if self.state is GatewayState.WAITING_HUMAN and not self._needs_ensure:
                return self.state
            self._check(client)
            return self.state
        finally:
            self._lock.release()

    def recover(self) -> None:
        """Au démarrage : tâches `running` (processus interrompu) remises en file, vieilles tâches purgées."""
        requeued = self._jobs.requeue_running()
        purged = self._jobs.purge()
        if requeued or purged:
            log.info("démarrage : %d tâche(s) remise(s) en file, %d purgée(s)", requeued, purged)

    def start(self) -> None:
        """Lance le thread worker (sans effet s'il tourne déjà)."""
        if self._thread is not None and self._thread.is_alive():
            return
        self.recover()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="auchan-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float | None = 10.0) -> None:
        """Demande l'arrêt et attend la fin de la tâche en cours (au plus `timeout` secondes).

        Le transport refuse aussitôt toute nouvelle requête (`Interrupted`) : la tâche en cours
        repart en file sans consommer d'essai, et sera rejouée au prochain démarrage.
        """
        self._stop.set()
        self._wake.set()
        client = self._client
        interrupt = getattr(client.transport, "interrupt", None) if client is not None else None
        if interrupt is not None:
            interrupt()
        if self._thread is not None:
            self._thread.join(timeout)

    def shutdown(self, close: Callable[[], None], timeout: float | None = 10.0) -> None:
        """`stop`, puis `close()` (fermeture de httpx et de SQLite) une fois le worker arrêté.

        Si le thread tourne encore après `timeout`, `close()` attend sous le verrou de la passerelle
        qu'il ait rendu la main : jamais un client fermé sous les pieds d'une tâche en cours.
        """
        self.stop(timeout)
        if self._thread is not None and self._thread.is_alive():
            log.warning("worker encore actif à l'arrêt : fermeture après la fin de sa tâche")
            with self._lock:
                close()
        else:
            close()

    # ---------- boucle du worker ----------

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()  # avant de regarder la file : un submit qui suit nous réveillera
            try:
                job = self.run_once()
            except Interrupted:
                job = None  # arrêt demandé pendant une vérification de session : la boucle s'arrête
            except Exception:
                log.exception("worker : erreur hors tâche")
                job = None
            if job is None or job.status is JobStatus.QUEUED:
                # Rien à faire (ou tâche rendue à la file) : attente HORS du verrou.
                self._wake.wait(self._poll_interval)

    # ---------- interne (toujours sous le verrou) ----------

    def _get_client(self) -> AuchanClient:
        if self._client is None:
            self._client = self._factory()
            self._service = CartService(self._client, max_cart_cents=self.max_cart_cents)
            self._needs_ensure = True
        return self._client

    def _reload_cookies(self, client: AuchanClient) -> None:
        """Relit le fichier de cookies s'il a changé (aucune requête) ; la session sera revérifiée."""
        reload = getattr(client.transport, "reload_if_changed", None)
        if reload is not None and reload():
            log.info("fichier de cookies modifié par un autre processus : relu")
            self._needs_ensure = True

    def _ensure(self, client: AuchanClient) -> None:
        client.session.ensure()
        self._needs_ensure = False
        if self.state is GatewayState.WAITING_HUMAN:
            log.info("session de nouveau valide")
        self.state = GatewayState.OK

    def _check(self, client: AuchanClient) -> None:
        try:
            self._ensure(client)
        except Interrupted:
            raise
        except NotAuthenticated:
            self._waiting_human()
        except DataDomeChallenge as exc:
            self._block(exc)
        except Exception as exc:
            if self.state is not GatewayState.WAITING_HUMAN:
                raise
            # 5xx, SchemaChanged, réseau… : on reste en attente, et le prochain essai attend un
            # nouveau changement du fichier de cookies (ou un `check_session()` explicite).
            self._needs_ensure = False
            log.warning(
                "session non vérifiée (%s) : nouvel essai au prochain changement des cookies", type(exc).__name__
            )
        else:
            self._success(client)

    def _waiting_human(self) -> None:
        if self.state is not GatewayState.WAITING_HUMAN:
            log.warning("session expirée : en attente d'une connexion humaine (aucune requête d'ici là)")
        self.state = GatewayState.WAITING_HUMAN
        self._needs_ensure = False  # n'attendre que le prochain changement du fichier de cookies

    def _block(self, exc: DataDomeChallenge) -> None:
        # Ni l'URL du challenge (identifiants DataDome) ni rien de personnel : date et raison seulement.
        value = json.dumps({"since": iso(utc_now()), "reason": f"datadome_http_{exc.status}"})
        self._states.set(BLOCKED_KEY, value)
        self.state = GatewayState.BLOCKED
        log.error("DataDome a bloqué une requête (HTTP %s) : passerelle bloquée", exc.status)

    def _success(self, client: AuchanClient) -> None:
        self.last_success = utc_now()
        self._states.set(LAST_SUCCESS_KEY, self.last_success.isoformat())
        self._save_cookies(client)

    def _save_cookies(self, client: AuchanClient) -> None:
        try:
            client.transport.save()
        except OSError as exc:
            log.warning("cookies non enregistrés : %s", type(exc).__name__)

    def _run(self, client: AuchanClient, job: Job) -> Job | None:
        self._jobs.set_status(job.id, JobStatus.RUNNING)
        try:
            self._ensure(client)  # avant chaque tâche
            status, result = self._execute(client, job)
        except Interrupted:
            # Arrêt du service avant un envoi : rejouée au prochain démarrage, sans consommer d'essai
            # (une synchro rejouée ne double rien : quantités cibles).
            self._jobs.set_status(job.id, JobStatus.QUEUED)
            log.info("tâche %s : remise en file (arrêt du service)", job.id)
        except NotAuthenticated:
            # Rejouée telle quelle après reconnexion, sauf si la session est refusée à répétition
            # (403 durable, etc.) : sinon chaque `import-chrome` relancerait la même boucle.
            self._retry_or_fail(job, "session refusée à répétition")
            self._waiting_human()
        except NetworkError:
            self._retry_or_fail(job, "réseau indisponible")  # passager : la passerelle reste `ok`
            log.warning("tâche %s : réseau indisponible", job.id)
        except DataDomeChallenge as exc:
            self._jobs.set_status(job.id, JobStatus.BLOCKED, error=f"DataDome (HTTP {exc.status})")
            self._block(exc)
        except AuchanError as exc:
            self._jobs.set_status(job.id, JobStatus.FAILED, error=_job_error(exc))
            log.warning("tâche %s : échec (%s)", job.id, type(exc).__name__)
            self._save_cookies(client)  # la session a répondu : ses cookies valent d'être gardés
        except Exception as exc:
            self._jobs.set_status(job.id, JobStatus.FAILED, error=f"erreur interne ({type(exc).__name__})")
            log.error("tâche %s : erreur interne %s", job.id, type(exc).__name__, exc_info=True)
        else:
            self._jobs.set_status(job.id, status, result=result)
            log.info("tâche %s : %s", job.id, status)
            self._success(client)
        finally:
            if self.state is GatewayState.WAITING_HUMAN:
                # Vérification de session ratée (quelle qu'en soit la cause) : plus aucune requête
                # avant le prochain changement du fichier de cookies.
                self._needs_ensure = False
        return self._jobs.get(job.id)

    def _retry_or_fail(self, job: Job, error: str) -> None:
        if self._jobs.bump_attempts(job.id) >= MAX_ATTEMPTS:
            self._jobs.set_status(job.id, JobStatus.FAILED, error=error)
            log.warning("tâche %s : abandonnée après %d essais", job.id, MAX_ATTEMPTS)
        else:
            self._jobs.set_status(job.id, JobStatus.QUEUED)

    def _execute(self, client: AuchanClient, job: Job) -> tuple[JobStatus, dict]:
        assert self._service is not None
        payload = job.payload
        if job.kind == "set_item":
            res = self._service.set_quantity(
                payload["product_id"], payload["offer_id"], payload["quantity"], force=bool(payload.get("force"))
            )
            return JobStatus.DONE, {
                "product_id": payload["product_id"],
                "requested": res.requested,
                "actual": res.actual,
                "ok": res.ok,
                "cart_total_cents": res.cart.total.amount if res.cart.total is not None else None,
            }
        if job.kind == "sync":
            return self._execute_sync(client, payload)
        raise ValueError(f"type de tâche inconnu : {job.kind!r}")

    def _candidate_favorites(self, client: AuchanClient) -> list:
        """Favoris pour les candidats ; illisibles (`ApiError`, `SchemaChanged`) : aucun, la tâche continue."""
        try:
            return client.catalog.favorites()
        except (ApiError, SchemaChanged) as exc:
            log.warning("favoris illisibles pour les candidats (%s) : ignorés", type(exc).__name__)
            return []

    def _candidates(self, client: AuchanClient, label: str, favorites: list) -> list[Candidate]:
        """Candidats d'un article. Le panier est déjà écrit : une recherche en échec (`ApiError`,
        `SchemaChanged`) donne une liste vide au lieu de faire échouer la tâche. DataDome, session et
        réseau remontent (traitement habituel de `_run`)."""
        try:
            return find_candidates(client.catalog, label, favorites)
        except (ApiError, SchemaChanged) as exc:
            log.warning("recherche de candidats en échec (%s) : aucun candidat", type(exc).__name__)
            return []

    def _execute_sync(self, client: AuchanClient, payload: dict) -> tuple[JobStatus, dict]:
        assert self._service is not None
        wanted = [WantedItem(i["label"], i.get("quantity")) for i in payload["items"]]
        res = self._service.sync(wanted, self._mappings.all())

        favorites = None  # lus au plus une fois par synchro, seulement si un choix est à faire
        searches = 0
        needs_choice = False
        items: list[dict[str, Any]] = []
        for item in res.items:
            candidates: list[Candidate] = []
            reason = item.reason
            refused = _refused_by_auchan(item)
            if refused:
                # Auchan refuse le produit : correspondance gardée mais périmée, un humain choisira.
                self._mappings.mark_stale(item.key)
            if item.status is ItemStatus.NEEDS_CHOICE or refused:
                needs_choice = True
                if searches >= MAX_CANDIDATE_SEARCHES:
                    if item.status is ItemStatus.NEEDS_CHOICE:
                        reason = NOT_SEARCHED_REASON  # un article refusé garde son code Auchan
                else:
                    searches += 1
                    if favorites is None:
                        favorites = self._candidate_favorites(client)
                    candidates = self._candidates(client, item.label, favorites)
                    if refused and item.mapping is not None:
                        candidates = [c for c in candidates if c.product_id != item.mapping.product_id]
            mapping = item.mapping
            items.append(
                {
                    "label": item.label,
                    "key": item.key,
                    "status": item.status.value,
                    "product_id": mapping.product_id if mapping else None,
                    "name": mapping.name if mapping else None,
                    "before": item.before,
                    "after": _quantity(res.cart, mapping.product_id if mapping else None),
                    "reason": reason,
                    "candidates": [asdict(c) for c in candidates],
                }
            )
        result = {
            "items": items,
            "cart_total_cents": res.cart.total.amount if res.cart.total is not None else None,
        }
        return (JobStatus.NEEDS_CHOICE if needs_choice else JobStatus.DONE), result

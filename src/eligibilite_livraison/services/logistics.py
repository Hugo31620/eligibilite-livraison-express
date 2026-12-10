"""Tableau de préparation des livraisons du jour, alimenté par le flux (ADR-0010).

- ``DeliveryPlanningService`` est le consommateur métier : chaque commande reçue est classée
  express ou standard par le modèle, puis posée sur le tableau ;
- ``DeliveryBoard`` garde l'état du tableau et réveille l'interface à chaque changement
  (le navigateur est notifié en Server-Sent Events, sans scrutation).
"""

import logging
import threading
from collections.abc import Callable
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from eligibilite_livraison.domain.delivery import DeliveryLane, DeliveryTask
from eligibilite_livraison.domain.errors import OrderNotFoundError
from eligibilite_livraison.domain.events import OrderReceived
from eligibilite_livraison.domain.security import utc_now
from eligibilite_livraison.services.predictor import PredictorProvider

logger = logging.getLogger(__name__)


class BoardSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: int = 0
    express: int = 0
    standard: int = 0
    prepared: int = 0
    express_to_prepare: int = 0
    out_of_stock: int = 0


class BoardSnapshot(BaseModel):
    """Photographie cohérente du tableau pour un jour donné."""

    model_config = ConfigDict(frozen=True)

    version: int
    days: list[date]
    day: date | None
    summary: BoardSummary
    tasks: list[DeliveryTask]


def _preparation_order(task: DeliveryTask) -> tuple:
    """Ce qui reste à faire d'abord, l'express avant le standard, puis par heure de commande."""
    return (task.prepared, task.lane != DeliveryLane.EXPRESS, task.order.hour, task.order_id)


class DeliveryBoard:
    """État partagé entre le fil du consommateur et les requêtes de l'interface (thread-safe).

    La « journée en cours » est celle de la dernière commande reçue. Au-delà de ``days_kept``
    jours, ceux qui n'ont plus reçu de commande depuis le plus longtemps sont oubliés : la
    mémoire reste bornée même si le flux tourne des semaines.
    """

    def __init__(self, days_kept: int = 14, clock: Callable[[], datetime] = utc_now) -> None:
        if days_kept < 1:
            raise ValueError("days_kept doit être strictement positif.")
        self._days_kept = days_kept
        self._clock = clock
        self._tasks_by_day: dict[date, dict[str, DeliveryTask]] = {}
        self._day_of_order: dict[str, date] = {}
        self._last_activity: dict[date, int] = {}  # jour → version de sa dernière arrivée
        self._current_day: date | None = None
        self._version = 0
        self._closed = False
        self._changed = threading.Condition()

    # ─────────────────────────── écritures ───────────────────────────
    def upsert(self, task: DeliveryTask) -> bool:
        """Pose la tâche sur le tableau. Retourne False si la commande y était déjà.

        Idempotent : un message relivré (garantie « au moins une fois ») ne crée pas de
        doublon et ne perd pas le travail déjà fait par le logisticien.
        """
        with self._changed:
            existing = self._find(task.order_id)
            if existing is not None:
                task = task.model_copy(
                    update={"prepared": existing.prepared, "prepared_at": existing.prepared_at}
                )
                if existing.delivery_date != task.delivery_date:  # date corrigée par la source
                    self._remove(existing)
            self._tasks_by_day.setdefault(task.delivery_date, {})[task.order_id] = task
            self._day_of_order[task.order_id] = task.delivery_date
            self._bump()
            if existing is None:
                self._current_day = task.delivery_date
                self._last_activity[task.delivery_date] = self._version
            self._forget_old_days()
            return existing is None

    def mark_prepared(self, order_id: str, prepared: bool = True) -> DeliveryTask:
        with self._changed:
            task = self._find(order_id)
            if task is None:
                raise OrderNotFoundError(f"Aucune livraison {order_id} sur le tableau.")
            updated = task.model_copy(
                update={"prepared": prepared, "prepared_at": self._clock() if prepared else None}
            )
            self._tasks_by_day[task.delivery_date][order_id] = updated
            self._bump()
            return updated

    def close(self) -> None:
        """Réveille tous les lecteurs en attente : utilisé à l'arrêt du service."""
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    # ─────────────────────────── lectures ───────────────────────────
    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def version(self) -> int:
        with self._changed:
            return self._version

    def snapshot(self, day: date | None = None) -> BoardSnapshot:
        """Le jour demandé, ou par défaut la journée en cours (dernière commande reçue)."""
        with self._changed:
            days = sorted(self._tasks_by_day, reverse=True)
            if day is None:
                day = self._current_day
            tasks = sorted(self._tasks_by_day.get(day, {}).values(), key=_preparation_order)
            return BoardSnapshot(
                version=self._version,
                days=days,
                day=day,
                summary=_summarize(tasks),
                tasks=tasks,
            )

    def wait_for_change(self, known_version: int, timeout: float) -> int:
        """Bloque jusqu'à ce que le tableau change (ou ``timeout``) ; retourne la version."""
        with self._changed:
            self._changed.wait_for(
                lambda: self._version != known_version or self._closed, timeout=timeout
            )
            return self._version

    # ─────────────────────────── interne ───────────────────────────
    def _find(self, order_id: str) -> DeliveryTask | None:
        day = self._day_of_order.get(order_id)
        return None if day is None else self._tasks_by_day[day][order_id]

    def _remove(self, task: DeliveryTask) -> None:
        tasks = self._tasks_by_day[task.delivery_date]
        del tasks[task.order_id]
        if not tasks:
            self._drop_day(task.delivery_date)
        del self._day_of_order[task.order_id]

    def _forget_old_days(self) -> None:
        while len(self._tasks_by_day) > self._days_kept:
            day = min(self._tasks_by_day, key=lambda known: self._last_activity.get(known, 0))
            for order_id in self._tasks_by_day[day]:
                del self._day_of_order[order_id]
            self._drop_day(day)
            logger.info("Journée du %s retirée du tableau (%d jours gardés)", day, self._days_kept)

    def _drop_day(self, day: date) -> None:
        del self._tasks_by_day[day]
        self._last_activity.pop(day, None)
        if self._current_day == day:
            self._current_day = max(self._tasks_by_day, default=None)

    def _bump(self) -> None:
        self._version += 1
        self._changed.notify_all()


def _summarize(tasks: list[DeliveryTask]) -> BoardSummary:
    express = [task for task in tasks if task.lane == DeliveryLane.EXPRESS]
    return BoardSummary(
        total=len(tasks),
        express=len(express),
        standard=len(tasks) - len(express),
        prepared=sum(task.prepared for task in tasks),
        express_to_prepare=sum(not task.prepared for task in express),
        out_of_stock=sum(task.out_of_stock for task in tasks),
    )


class DeliveryPlanningService:
    """Consommateur métier du flux : prédit, puis pose la commande sur le tableau."""

    def __init__(self, predictors: PredictorProvider, board: DeliveryBoard) -> None:
        self._predictors = predictors
        self._board = board

    def handle(self, event: OrderReceived) -> DeliveryTask:
        """Raises: ModelUnavailableError (le message sera remis plus tard par le consommateur)."""
        prediction = self._predictors.get().predict(event.order)
        task = DeliveryTask.plan(event, prediction)
        is_new = self._board.upsert(task)
        logger.info(
            "Commande %s (%s) → %s, p=%.2f, livraison du %s%s",
            task.order_id,
            task.source.value,
            task.lane.value,
            task.probability,
            task.delivery_date,
            "" if is_new else " (déjà reçue)",
        )
        return task

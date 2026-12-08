"""Tableau de préparation des livraisons du jour (consommateur du flux, ADR-0010).

Lancement : ``uvicorn eligibilite_livraison.logistics_ui.app:create_app --factory``

    RabbitMQ ──► fil consommateur ──► DeliveryPlanningService ──► DeliveryBoard
                                                                    │ Server-Sent Events
                                                     navigateur(s) ◄┘

Un seul consommateur RabbitMQ par service ; les navigateurs, eux, lisent le tableau. Ouvrir
l'interface sur plusieurs postes ne partage donc pas les commandes entre eux.
"""

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date
from importlib import resources

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from eligibilite_livraison import PROJECT_NAME, __version__
from eligibilite_livraison.abstractions.order_events import OrderEventConsumer
from eligibilite_livraison.config import Settings
from eligibilite_livraison.domain.delivery import DeliveryTask
from eligibilite_livraison.domain.errors import OrderNotFoundError
from eligibilite_livraison.infrastructure.factory import build_event_consumer, build_model_reader
from eligibilite_livraison.observability import setup_observability
from eligibilite_livraison.observability.metrics import metrics_endpoint, register_app_info
from eligibilite_livraison.observability.middleware import ObservabilityMiddleware
from eligibilite_livraison.observability.prediction_monitor import PrometheusPredictionObserver
from eligibilite_livraison.services.logistics import (
    BoardSnapshot,
    DeliveryBoard,
    DeliveryPlanningService,
)
from eligibilite_livraison.services.predictor import PredictorProvider

logger = logging.getLogger(__name__)

SERVICE_NAME = "express-logistics"
# Le navigateur reçoit un commentaire SSE au moins toutes les 15 s : les proxys ne coupent pas.
_KEEP_ALIVE_SECONDS = 15.0
_MODEL_POLL_SECONDS = 5.0


@dataclass(frozen=True)
class LogisticsContainer:
    predictors: PredictorProvider
    board: DeliveryBoard
    consumer: OrderEventConsumer
    settings: Settings = field(default_factory=Settings)


def build_logistics_container(settings: Settings | None = None) -> LogisticsContainer:
    """N'a besoin que du modèle et du courtier : aucun accès à MongoDB (moindre privilège)."""
    settings = settings or Settings.from_env()
    return LogisticsContainer(
        predictors=PredictorProvider(
            build_model_reader(settings),
            settings.model_version,
            settings.prediction_threshold,
            PrometheusPredictionObserver(settings.drift_window_size),
        ),
        board=DeliveryBoard(days_kept=settings.logistics_days_kept),
        consumer=build_event_consumer(settings),
        settings=settings,
    )


class PreparedUpdate(BaseModel):
    prepared: bool = True


def _consume(container: LogisticsContainer, stop: threading.Event) -> None:
    """Fil consommateur : attend le modèle, puis traite le flux jusqu'à l'arrêt."""
    while not stop.is_set() and not container.predictors.is_ready():
        logger.warning("Modèle indisponible : consommation du flux en attente")
        stop.wait(_MODEL_POLL_SECONDS)
    planning = DeliveryPlanningService(container.predictors, container.board)
    container.consumer.run(planning.handle, stop)


def create_app(container: LogisticsContainer | None = None) -> FastAPI:
    """Crée l'interface. Les tests injectent leur propre ``container``."""
    container = container or build_logistics_container()
    setup_observability(container.settings, SERVICE_NAME)
    register_app_info(container.settings.env)
    board = container.board
    stop = threading.Event()
    worker = threading.Thread(target=_consume, args=(container, stop), name="consumer", daemon=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        worker.start()
        yield
        stop.set()
        board.close()  # libère les flux SSE en attente
        worker.join(timeout=5)

    app = FastAPI(
        title=f"{PROJECT_NAME} — logistique",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/health", include_in_schema=False)
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready() -> JSONResponse:
        checks = {"model": container.predictors.is_ready(), "consumer": worker.is_alive()}
        status = 200 if all(checks.values()) else 503
        body = {"status": "ready" if status == 200 else "not_ready", "checks": checks}
        return JSONResponse(body, status_code=status)

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> str:
        page = resources.files("eligibilite_livraison.logistics_ui") / "static" / "index.html"
        return page.read_text(encoding="utf-8")

    @app.get("/api/board")
    def get_board(day: date | None = None) -> BoardSnapshot:
        return board.snapshot(day)

    @app.post("/api/tasks/{order_id}/prepared")
    def mark_prepared(order_id: str, update: PreparedUpdate) -> DeliveryTask:
        try:
            return board.mark_prepared(order_id, update.prepared)
        except OrderNotFoundError as error:
            raise HTTPException(404, {"code": error.code, "message": str(error)}) from error

    @app.get("/api/stream")
    async def stream(request: Request) -> StreamingResponse:
        """Server-Sent Events : un message à chaque changement du tableau, sans scrutation."""

        async def events() -> AsyncIterator[str]:
            known = -1
            while not board.closed and not await request.is_disconnected():
                version = await asyncio.to_thread(board.wait_for_change, known, _KEEP_ALIVE_SECONDS)
                if version != known:
                    known = version
                    yield f"event: board\ndata: {json.dumps({'version': version})}\n\n"
                else:
                    yield ": keep-alive\n\n"

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(events(), media_type="text/event-stream", headers=headers)

    app.add_route("/metrics", metrics_endpoint, include_in_schema=False)
    app.add_middleware(ObservabilityMiddleware)
    return app

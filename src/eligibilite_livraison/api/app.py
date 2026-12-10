"""Fabrique de l'application FastAPI.

Lancement : ``uvicorn eligibilite_livraison.api.app:create_app --factory``
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from eligibilite_livraison import PROJECT_NAME, __version__
from eligibilite_livraison.api.errors import register_error_handlers
from eligibilite_livraison.api.routes import health, model, orders, predictions
from eligibilite_livraison.container import AppContainer, build_container
from eligibilite_livraison.observability import setup_observability
from eligibilite_livraison.observability.metrics import metrics_endpoint, register_app_info
from eligibilite_livraison.observability.middleware import ObservabilityMiddleware

SERVICE_NAME = "express-api"
_TAGS = [
    {"name": "health", "description": "Sonde de vivacité et de disponibilité"},
    {"name": "orders", "description": "Collecte des commandes"},
    {"name": "predictions", "description": "Prédiction d'éligibilité à la livraison express"},
    {"name": "model", "description": "Métadonnées du modèle en service"},
]


def create_app(container: AppContainer | None = None) -> FastAPI:
    """Crée l'application. Les tests injectent leur propre ``container``."""
    container = container or build_container()
    setup_observability(container.settings, SERVICE_NAME)
    register_app_info(container.settings.env)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container.predictors.is_ready()  # chauffe le modèle ; l'API démarre même s'il manque
        yield

    # En production, ni /docs ni /openapi.json : on n'expose pas la carte de l'API (ADR-0006).
    docs = container.settings.expose_api_docs
    app = FastAPI(
        title=f"{PROJECT_NAME} API",
        version=__version__,
        description="API de prédiction d'éligibilité à la livraison express.",
        openapi_tags=_TAGS,
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.container = container
    register_error_handlers(app)
    for module in (health, orders, predictions, model):
        app.include_router(module.router)
    # Réseau interne uniquement : le proxy ne route pas /metrics (ADR-0006, ADR-0011).
    app.add_route("/metrics", metrics_endpoint, include_in_schema=False)
    app.add_middleware(ObservabilityMiddleware)
    return app

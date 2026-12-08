"""Racine de composition : seul endroit où l'on assemble les briques concrètes."""

from dataclasses import dataclass

from eligibilite_livraison.abstractions.order_store import OrderStore
from eligibilite_livraison.config import Settings
from eligibilite_livraison.infrastructure.factory import build_infrastructure
from eligibilite_livraison.observability.prediction_monitor import PrometheusPredictionObserver
from eligibilite_livraison.services.authentication import AuthenticationService
from eligibilite_livraison.services.orders import OrderCollectionService
from eligibilite_livraison.services.predictor import PredictorProvider


@dataclass(frozen=True)
class AppContainer:
    settings: Settings
    order_store: OrderStore
    orders: OrderCollectionService
    predictors: PredictorProvider
    authentication: AuthenticationService


def build_container(settings: Settings | None = None) -> AppContainer:
    settings = settings or Settings.from_env()
    infrastructure = build_infrastructure(settings)
    return AppContainer(
        settings=settings,
        order_store=infrastructure.order_store,
        orders=OrderCollectionService(infrastructure.order_store, infrastructure.event_publisher),
        predictors=PredictorProvider(
            infrastructure.model_repository,
            settings.model_version,
            settings.prediction_threshold,
            PrometheusPredictionObserver(settings.drift_window_size),
        ),
        authentication=AuthenticationService(infrastructure.api_key_store),
    )

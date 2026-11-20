"""Collecte des commandes (POST /v1/orders) : persistance, puis mise en file d'attente."""

import logging
from collections.abc import Callable
from datetime import datetime

from eligibilite_livraison.abstractions.order_events import OrderEventPublisher
from eligibilite_livraison.abstractions.order_store import OrderStore
from eligibilite_livraison.domain.errors import EventPublicationError
from eligibilite_livraison.domain.events import OrderReceived, OrderSource
from eligibilite_livraison.domain.order import OrderFeatures, new_order_id
from eligibilite_livraison.domain.security import utc_now

logger = logging.getLogger(__name__)


class OrderCollectionService:
    def __init__(
        self,
        store: OrderStore,
        publisher: OrderEventPublisher,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._publisher = publisher
        self._clock = clock

    def collect(self, order: OrderFeatures) -> str:
        """Persiste la commande, la publie dans le flux et retourne son identifiant.

        Le stockage fait foi : si le courtier de messages est indisponible, la commande reste
        acceptée (202) et l'incident est journalisé (limite assumée, ADR-0010).
        """
        order_id = order.order_id or new_order_id()
        identified = order.model_copy(update={"order_id": order_id})
        self._store.save(identified)
        self._announce(identified)
        return order_id

    def get(self, order_id: str) -> OrderFeatures:
        return self._store.get(order_id)

    def _announce(self, order: OrderFeatures) -> None:
        now = self._clock()
        event = OrderReceived(
            source=OrderSource.API, delivery_date=now.date(), occurred_at=now, order=order
        )
        try:
            self._publisher.publish(event)
        except EventPublicationError as error:
            logger.error(
                "Commande %s enregistrée mais absente du flux temps réel : %s",
                order.order_id,
                error,
            )

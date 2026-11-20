"""Flux temps réel désactivé (aucun ``RABBITMQ_URL``) : dev local et tests sans courtier."""

import logging

from eligibilite_livraison.abstractions.order_events import OrderEventPublisher
from eligibilite_livraison.domain.events import OrderReceived

logger = logging.getLogger(__name__)


class DisabledEventPublisher(OrderEventPublisher):
    def publish(self, event: OrderReceived) -> None:
        logger.debug("Flux désactivé : commande %s non publiée", event.order_id)

"""Consommation des commandes reçues depuis RabbitMQ (rôle « consumer », ADR-0010).

Différences volontaires avec l'exemple du cours :

- ``auto_ack=False`` : avec ``auto_ack=True``, un message est supprimé dès sa réception ; si le
  traitement plante, il est perdu. Ici il n'est acquitté qu'après le succès du traitement.
- ``process_data_events`` au lieu de ``start_consuming`` : la boucle rend la main chaque
  seconde, ce qui permet un arrêt propre (``docker stop``) et une reconnexion automatique.
- ``basic_qos(prefetch_count)`` : le courtier n'envoie que quelques messages d'avance.
"""

import logging
import threading
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any

from opentelemetry.trace import SpanKind, Status, StatusCode
from pika.exceptions import AMQPError
from pydantic import ValidationError

from eligibilite_livraison.abstractions.order_events import OrderEventConsumer, OrderEventHandler
from eligibilite_livraison.domain.errors import ModelUnavailableError
from eligibilite_livraison.domain.events import OrderReceived
from eligibilite_livraison.infrastructure.rabbitmq.publisher import ConnectionFactory
from eligibilite_livraison.infrastructure.rabbitmq.topology import (
    dead_letter_queue,
    declare_topology,
)
from eligibilite_livraison.observability.metrics import EVENT_DELIVERY_DELAY, EVENTS_CONSUMED
from eligibilite_livraison.observability.tracing import extract_context, get_tracer

logger = logging.getLogger(__name__)


class RabbitMqOrderEventConsumer(OrderEventConsumer):
    def __init__(
        self,
        connect: ConnectionFactory,
        queue: str,
        *,
        prefetch_count: int = 20,
        retry_delay_seconds: float = 5.0,
        reconnect_delay_seconds: float = 5.0,
    ) -> None:
        self._connect = connect
        self._queue = queue
        self._prefetch_count = prefetch_count
        self._retry_delay = retry_delay_seconds
        self._reconnect_delay = reconnect_delay_seconds

    def run(self, handler: OrderEventHandler, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self._consume(handler, stop)
            except AMQPError as error:
                logger.warning(
                    "RabbitMQ injoignable (%s), nouvel essai dans %.0f s",
                    type(error).__name__,
                    self._reconnect_delay,
                )
                stop.wait(self._reconnect_delay)
        logger.info("Consommation de la file %s arrêtée", self._queue)

    def _consume(self, handler: OrderEventHandler, stop: threading.Event) -> None:
        connection = self._connect()
        try:
            channel = connection.channel()
            declare_topology(channel, self._queue)
            channel.basic_qos(prefetch_count=self._prefetch_count)

            def on_message(channel: Any, method: Any, properties: Any, body: bytes) -> None:
                headers = getattr(properties, "headers", None)
                self.handle_delivery(
                    channel, method.delivery_tag, body, handler, stop, headers=headers
                )

            channel.basic_consume(queue=self._queue, on_message_callback=on_message, auto_ack=False)
            logger.info("En attente de commandes sur la file %s", self._queue)
            while not stop.is_set():
                connection.process_data_events(time_limit=1)
        finally:
            if connection.is_open:
                try:
                    connection.close()
                except AMQPError:
                    logger.debug("Fermeture d'une connexion RabbitMQ déjà rompue", exc_info=True)

    def handle_delivery(
        self,
        channel: Any,
        delivery_tag: int,
        body: bytes,
        handler: OrderEventHandler,
        stop: threading.Event,
        *,
        headers: Mapping[str, Any] | None = None,
    ) -> None:
        """Décide du sort d'un message : acquitté, remis plus tard ou écarté (messages morts).

        Le traitement est un span enfant de la publication (contexte lu dans ``headers``).
        """
        with get_tracer().start_as_current_span(
            f"{self._queue} process",
            context=extract_context(headers),
            kind=SpanKind.CONSUMER,
            attributes={"messaging.system": "rabbitmq", "messaging.destination.name": self._queue},
        ) as span:
            outcome = self._handle(channel, delivery_tag, body, handler, stop)
            span.set_attribute("messaging.outcome", outcome)
            if outcome == "dead_letter":
                span.set_status(Status(StatusCode.ERROR))
            EVENTS_CONSUMED.labels(outcome=outcome).inc()

    def _handle(
        self,
        channel: Any,
        delivery_tag: int,
        body: bytes,
        handler: OrderEventHandler,
        stop: threading.Event,
    ) -> str:
        try:
            event = OrderReceived.model_validate_json(body)
        except ValidationError as error:
            logger.error(
                "Message illisible écarté vers %s : %d erreur(s) de format",
                dead_letter_queue(self._queue),
                error.error_count(),
            )
            channel.basic_reject(delivery_tag=delivery_tag, requeue=False)
            return "dead_letter"
        try:
            handler(event)
        except ModelUnavailableError as error:
            logger.warning("Commande %s remise en file : %s", event.order_id, error)
            stop.wait(self._retry_delay)  # pas de boucle à vide tant que le modèle manque
            channel.basic_nack(delivery_tag=delivery_tag, requeue=True)
            return "requeue"
        except Exception:
            logger.exception(
                "Commande %s non traitée, écartée vers %s",
                event.order_id,
                dead_letter_queue(self._queue),
            )
            channel.basic_reject(delivery_tag=delivery_tag, requeue=False)
            return "dead_letter"
        channel.basic_ack(delivery_tag=delivery_tag)
        occurred_at = event.occurred_at
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=timezone.utc)
        delay = (datetime.now(timezone.utc) - occurred_at).total_seconds()
        EVENT_DELIVERY_DELAY.observe(max(delay, 0.0))
        return "ack"

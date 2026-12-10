"""Publication des commandes reçues dans RabbitMQ (rôle « publisher », ADR-0010)."""

import logging
import threading
from collections.abc import Callable
from typing import Any

import pika
from opentelemetry.trace import SpanKind, Status, StatusCode
from pika.exceptions import AMQPError

from eligibilite_livraison.abstractions.order_events import OrderEventPublisher
from eligibilite_livraison.domain.errors import EventPublicationError
from eligibilite_livraison.domain.events import OrderReceived
from eligibilite_livraison.infrastructure.rabbitmq.topology import declare_topology
from eligibilite_livraison.observability.metrics import EVENTS_PUBLISHED
from eligibilite_livraison.observability.tracing import get_tracer, inject_context

logger = logging.getLogger(__name__)

ConnectionFactory = Callable[[], Any]


def connection_factory(url: str) -> ConnectionFactory:
    """Connexion bloquante Pika ; l'URL (avec mot de passe) n'est jamais journalisée."""
    parameters = pika.URLParameters(url)
    parameters.connection_attempts = 1
    parameters.socket_timeout = 5
    parameters.blocked_connection_timeout = 30
    return lambda: pika.BlockingConnection(parameters)


class RabbitMqOrderEventPublisher(OrderEventPublisher):
    """Publication **confirmée** par le courtier (publisher confirms) et **persistante**.

    - Connexion paresseuse : l'API démarre même si RabbitMQ n'est pas encore prêt.
    - Une connexion Pika n'est pas thread-safe : un verrou sérialise les publications des
      requêtes HTTP traitées en parallèle.
    - Une connexion inactive peut être coupée par le courtier (heartbeat) : on se reconnecte
      et on réessaie une fois avant d'abandonner.
    """

    def __init__(self, connect: ConnectionFactory, queue: str) -> None:
        self._connect = connect
        self._queue = queue
        self._lock = threading.Lock()
        self._connection: Any = None
        self._channel: Any = None

    def publish(self, event: OrderReceived) -> None:
        """Le message emporte le contexte de trace (``traceparent``) : le traitement côté
        logisticien apparaît dans la même trace que la requête d'origine (ADR-0012)."""
        with get_tracer().start_as_current_span(
            f"{self._queue} publish",
            kind=SpanKind.PRODUCER,
            attributes={
                "messaging.system": "rabbitmq",
                "messaging.destination.name": self._queue,
                "messaging.message.id": event.order_id,
            },
        ) as span:
            try:
                self._publish(event, dict(inject_context({})))
            except EventPublicationError as error:
                EVENTS_PUBLISHED.labels(outcome="error").inc()
                span.set_status(Status(StatusCode.ERROR, str(error)))
                raise
            EVENTS_PUBLISHED.labels(outcome="ok").inc()

    def _publish(self, event: OrderReceived, headers: dict[str, str]) -> None:
        body = event.model_dump_json().encode("utf-8")
        properties = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=pika.DeliveryMode.Persistent,  # écrit sur disque par le courtier
            message_id=event.order_id,
            type=event.event_type,
            timestamp=int(event.occurred_at.timestamp()),
            headers=headers,
        )
        with self._lock:
            for attempt in (1, 2):
                try:
                    channel = self._ensure_channel()
                    # mandatory=True + confirmations : erreur si le message n'atteint aucune file.
                    channel.basic_publish(
                        exchange="",
                        routing_key=self._queue,
                        body=body,
                        properties=properties,
                        mandatory=True,
                    )
                    return
                except AMQPError as error:
                    self._reset()
                    if attempt == 2:
                        raise EventPublicationError(
                            f"RabbitMQ n'a pas accepté la commande {event.order_id} : "
                            f"{type(error).__name__}"
                        ) from error
                    logger.warning("Connexion RabbitMQ perdue, nouvelle tentative de publication")

    def close(self) -> None:
        with self._lock:
            self._reset()

    def _ensure_channel(self) -> Any:
        if self._channel is None or not self._channel.is_open:
            self._connection = self._connect()
            channel = self._connection.channel()
            channel.confirm_delivery()
            declare_topology(channel, self._queue)
            self._channel = channel
            logger.info("Connecté à RabbitMQ, publication dans la file %s", self._queue)
        return self._channel

    def _reset(self) -> None:
        connection, self._connection, self._channel = self._connection, None, None
        if connection is not None and connection.is_open:
            try:
                connection.close()
            except AMQPError:
                logger.debug("Fermeture d'une connexion RabbitMQ déjà rompue", exc_info=True)

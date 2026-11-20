"""Doublures du flux temps réel (ADR-0010) : tester sans courtier RabbitMQ."""

import threading
from datetime import date, datetime, timezone

from eligibilite_livraison.abstractions.new_order_source import (
    DatedOrder,
    NewOrderSource,
    OrderLogPage,
)
from eligibilite_livraison.abstractions.order_events import (
    OrderEventConsumer,
    OrderEventHandler,
    OrderEventPublisher,
)
from eligibilite_livraison.domain.errors import EventPublicationError
from eligibilite_livraison.domain.events import OrderReceived, OrderSource
from eligibilite_livraison.domain.order import OrderFeatures

NOW = datetime(2026, 11, 20, 9, 30, tzinfo=timezone.utc)


def order_event(
    valid_order: dict,
    order_id: str = "CMD-000001",
    delivery_date: date = date(2026, 11, 20),
    source: OrderSource = OrderSource.ERP,
) -> OrderReceived:
    return OrderReceived(
        source=source,
        delivery_date=delivery_date,
        occurred_at=NOW,
        order=OrderFeatures(order_id=order_id, **valid_order),
    )


class RecordingPublisher(OrderEventPublisher):
    """Garde les événements publiés ; peut échouer à partir de la N-ième publication."""

    def __init__(self, fail_from: int | None = None) -> None:
        self.events: list[OrderReceived] = []
        self._fail_from = fail_from

    def publish(self, event: OrderReceived) -> None:
        if self._fail_from is not None and len(self.events) + 1 >= self._fail_from:
            raise EventPublicationError("courtier indisponible")
        self.events.append(event)


class ListConsumer(OrderEventConsumer):
    """Livre une liste d'événements puis attend l'arrêt, comme un vrai consommateur."""

    def __init__(self, events: list[OrderReceived]) -> None:
        self.events = events
        self.delivered = threading.Event()

    def run(self, handler: OrderEventHandler, stop: threading.Event) -> None:
        for event in self.events:
            handler(event)
        self.delivered.set()
        stop.wait()


class FakeNewOrderSource(NewOrderSource):
    """Journal en mémoire trié par identifiant, avec le même filtre que l'adaptateur MongoDB."""

    def __init__(
        self, orders: list[DatedOrder] | None = None, invalid_ids: frozenset[str] = frozenset()
    ) -> None:
        self.orders = list(orders or [])
        self.invalid_ids = set(invalid_ids)

    def add(self, order: OrderFeatures, order_date: date) -> None:
        self.orders.append(DatedOrder(order, order_date))

    def latest_order_date(self) -> date | None:
        return max((dated.order_date for dated in self.orders), default=None)

    def read_after(self, position: str | None, limit: int, since: date | None) -> OrderLogPage:
        matching = sorted(
            (
                dated
                for dated in self.orders
                if (position is None or dated.order.order_id > position)
                and (since is None or dated.order_date >= since)
            ),
            key=lambda dated: dated.order.order_id,
        )[:limit]
        if not matching:
            return OrderLogPage(last_position=position)
        valid = [dated for dated in matching if dated.order.order_id not in self.invalid_ids]
        return OrderLogPage(
            orders=valid,
            last_position=matching[-1].order.order_id,
            rejected=len(matching) - len(valid),
        )

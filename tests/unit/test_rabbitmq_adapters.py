"""Adaptateurs RabbitMQ sans courtier : on vérifie ce qui est demandé au canal AMQP."""

import threading

import pytest

pika = pytest.importorskip("pika")

from pika.exceptions import AMQPConnectionError, StreamLostError  # noqa: E402

from eligibilite_livraison.domain.errors import (  # noqa: E402
    EventPublicationError,
    ModelUnavailableError,
)
from eligibilite_livraison.domain.events import OrderReceived  # noqa: E402
from eligibilite_livraison.infrastructure.rabbitmq.consumer import (  # noqa: E402
    RabbitMqOrderEventConsumer,
)
from eligibilite_livraison.infrastructure.rabbitmq.publisher import (  # noqa: E402
    RabbitMqOrderEventPublisher,
)
from eligibilite_livraison.infrastructure.rabbitmq.topology import (  # noqa: E402
    dead_letter_queue,
    declare_topology,
)
from tests.streaming_fakes import order_event  # noqa: E402

QUEUE = "orders.incoming"


class FakeChannel:
    def __init__(self, fail_publish: Exception | None = None) -> None:
        self.is_open = True
        self.declared: dict[str, dict] = {}
        self.published: list[dict] = []
        self.acks: list[tuple] = []
        self.confirms = False
        self._fail_publish = fail_publish

    def queue_declare(self, queue, durable, arguments):
        assert durable is True
        self.declared[queue] = arguments

    def confirm_delivery(self):
        self.confirms = True

    def basic_publish(self, **kwargs):
        if self._fail_publish is not None:
            raise self._fail_publish
        self.published.append(kwargs)

    def basic_ack(self, delivery_tag):
        self.acks.append(("ack", delivery_tag))

    def basic_nack(self, delivery_tag, requeue):
        self.acks.append(("nack", delivery_tag, requeue))

    def basic_reject(self, delivery_tag, requeue):
        self.acks.append(("reject", delivery_tag, requeue))


class FakeConnection:
    def __init__(self, channel: FakeChannel) -> None:
        self._channel = channel
        self.is_open = True

    def channel(self):
        return self._channel

    def close(self):
        self.is_open = False


# ───────────────────────────── topologie ─────────────────────────────
def test_queues_are_durable_quorum_queues_with_a_dead_letter_queue():
    channel = FakeChannel()
    declare_topology(channel, QUEUE)
    assert channel.declared[QUEUE]["x-queue-type"] == "quorum"
    assert channel.declared[QUEUE]["x-dead-letter-routing-key"] == dead_letter_queue(QUEUE)
    assert channel.declared[dead_letter_queue(QUEUE)] == {"x-queue-type": "quorum"}


# ───────────────────────────── publieur ─────────────────────────────
def test_publication_is_persistent_confirmed_and_in_json(valid_order):
    channel = FakeChannel()
    publisher = RabbitMqOrderEventPublisher(lambda: FakeConnection(channel), QUEUE)
    event = order_event(valid_order)

    publisher.publish(event)

    [message] = channel.published
    assert channel.confirms
    assert message["routing_key"] == QUEUE
    assert message["mandatory"] is True
    mode = message["properties"].delivery_mode
    assert getattr(mode, "value", mode) == 2  # 2 = persistant (écrit sur disque)
    assert message["properties"].message_id == event.order_id
    assert OrderReceived.model_validate_json(message["body"]) == event


def test_connection_is_opened_lazily_and_reused(valid_order):
    connections: list[FakeConnection] = []

    def connect():
        connections.append(FakeConnection(FakeChannel()))
        return connections[-1]

    publisher = RabbitMqOrderEventPublisher(connect, QUEUE)
    assert connections == []
    publisher.publish(order_event(valid_order, "CMD-1"))
    publisher.publish(order_event(valid_order, "CMD-2"))
    assert len(connections) == 1


def test_lost_connection_is_reopened_once(valid_order):
    channels = [FakeChannel(fail_publish=StreamLostError("coupée")), FakeChannel()]
    publisher = RabbitMqOrderEventPublisher(lambda: FakeConnection(channels.pop(0)), QUEUE)
    publisher.publish(order_event(valid_order))
    assert channels == []


def test_unavailable_broker_raises_a_domain_error(valid_order):
    def connect():
        raise AMQPConnectionError("refusée")

    publisher = RabbitMqOrderEventPublisher(connect, QUEUE)
    with pytest.raises(EventPublicationError, match="CMD-000001"):
        publisher.publish(order_event(valid_order))


# ──────────────────────────── consommateur ────────────────────────────
@pytest.fixture
def consumer():
    return RabbitMqOrderEventConsumer(lambda: None, QUEUE, retry_delay_seconds=0)


def _deliver(consumer, body, handler):
    channel = FakeChannel()
    consumer.handle_delivery(channel, 7, body, handler, threading.Event())
    return channel.acks


def test_message_is_acknowledged_only_after_successful_handling(consumer, valid_order):
    received = []
    acks = _deliver(consumer, order_event(valid_order).model_dump_json().encode(), received.append)
    assert [event.order_id for event in received] == ["CMD-000001"]
    assert acks == [("ack", 7)]


def test_unreadable_message_goes_to_the_dead_letter_queue(consumer):
    def never_called(event):
        raise AssertionError("un message illisible ne doit pas être traité")

    assert _deliver(consumer, b'{"pas": "une commande"}', never_called) == [("reject", 7, False)]


def test_failing_message_goes_to_the_dead_letter_queue(consumer, valid_order):
    def broken(event):
        raise RuntimeError("bogue")

    body = order_event(valid_order).model_dump_json().encode()
    assert _deliver(consumer, body, broken) == [("reject", 7, False)]


def test_message_is_requeued_while_the_model_is_missing(consumer, valid_order):
    def no_model(event):
        raise ModelUnavailableError("pas encore entraîné")

    body = order_event(valid_order).model_dump_json().encode()
    assert _deliver(consumer, body, no_model) == [("nack", 7, True)]


def test_consumer_retries_until_stopped_when_the_broker_is_down():
    stop, attempts = threading.Event(), []

    def connect():
        attempts.append(1)
        if len(attempts) == 3:
            stop.set()
        raise AMQPConnectionError("refusée")

    RabbitMqOrderEventConsumer(connect, QUEUE, reconnect_delay_seconds=0).run(print, stop)
    assert len(attempts) == 3


# ─────────────────────── traces et métriques (ADR-0011, ADR-0012) ───────────────────────
TRACEPARENT = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def _counter(name, **labels):
    from prometheus_client import REGISTRY

    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_publication_carries_the_trace_context(valid_order):
    from opentelemetry import trace

    from eligibilite_livraison.observability.tracing import extract_context

    channel = FakeChannel()
    publisher = RabbitMqOrderEventPublisher(lambda: FakeConnection(channel), QUEUE)
    parent = extract_context({"traceparent": TRACEPARENT})
    with trace.get_tracer("test").start_as_current_span("POST /v1/orders", context=parent):
        publisher.publish(order_event(valid_order))

    [message] = channel.published
    traceparent = message["properties"].headers["traceparent"]
    assert traceparent.split("-")[1] == "0af7651916cd43dd8448eb211c80319c"


def test_publications_are_counted(valid_order):
    before_ok, before_error = (
        _counter("express_events_published_total", outcome="ok"),
        _counter("express_events_published_total", outcome="error"),
    )
    RabbitMqOrderEventPublisher(lambda: FakeConnection(FakeChannel()), QUEUE).publish(
        order_event(valid_order)
    )

    def refused():
        raise AMQPConnectionError("refusée")

    with pytest.raises(EventPublicationError):
        RabbitMqOrderEventPublisher(refused, QUEUE).publish(order_event(valid_order))
    assert _counter("express_events_published_total", outcome="ok") == before_ok + 1
    assert _counter("express_events_published_total", outcome="error") == before_error + 1


def test_processing_continues_the_publisher_trace(consumer, valid_order):
    from eligibilite_livraison.observability.tracing import current_trace_ids

    seen = []
    consumer.handle_delivery(
        FakeChannel(),
        7,
        order_event(valid_order).model_dump_json().encode(),
        lambda _event: seen.append(current_trace_ids()),
        threading.Event(),
        headers={"traceparent": TRACEPARENT},
    )
    assert seen[0][0] == "0af7651916cd43dd8448eb211c80319c"


def test_message_outcomes_and_delivery_delay_are_measured(consumer, valid_order):
    before = {
        outcome: _counter("express_events_consumed_total", outcome=outcome)
        for outcome in ("ack", "dead_letter")
    }
    delays_before = _counter("express_event_delivery_delay_seconds_count")

    _deliver(consumer, order_event(valid_order).model_dump_json().encode(), lambda _e: None)
    _deliver(consumer, b"pas du json", lambda _e: None)

    assert _counter("express_events_consumed_total", outcome="ack") == before["ack"] + 1
    assert (
        _counter("express_events_consumed_total", outcome="dead_letter")
        == before["dead_letter"] + 1
    )
    assert _counter("express_event_delivery_delay_seconds_count") == delays_before + 1

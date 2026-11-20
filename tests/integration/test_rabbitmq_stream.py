"""Flux de bout en bout sur un vrai RabbitMQ (ADR-0010).

Ne tourne que si ``RABBITMQ_TEST_URL`` est défini (CI, ou en local avec le compose de test :
``$env:RABBITMQ_TEST_URL="amqp://livraison:livraison@localhost:5673/%2F"; pytest``). Chaque test
utilise une file jetable, supprimée à la fin.
"""

import os
import threading
import uuid

import pytest

RABBITMQ_TEST_URL = os.environ.get("RABBITMQ_TEST_URL")
pytestmark = pytest.mark.skipif(
    not RABBITMQ_TEST_URL, reason="RABBITMQ_TEST_URL non défini : pas de courtier pour ce test"
)


@pytest.fixture
def queue():
    pika = pytest.importorskip("pika")
    from eligibilite_livraison.infrastructure.rabbitmq.topology import dead_letter_queue

    name = f"test.orders.{uuid.uuid4().hex[:8]}"
    yield name
    connection = pika.BlockingConnection(pika.URLParameters(RABBITMQ_TEST_URL))
    channel = connection.channel()
    for queue_name in (name, dead_letter_queue(name)):
        channel.queue_delete(queue=queue_name)
    connection.close()


@pytest.fixture
def connect():
    from eligibilite_livraison.infrastructure.rabbitmq.publisher import connection_factory

    return connection_factory(RABBITMQ_TEST_URL)


def _consume_until(consumer, count):
    """Consomme dans un fil jusqu'à ``count`` messages traités."""
    received, stop = [], threading.Event()

    def handler(event):
        received.append(event)
        if len(received) >= count:
            stop.set()

    worker = threading.Thread(target=consumer.run, args=(handler, stop), daemon=True)
    worker.start()
    worker.join(timeout=20)
    stop.set()
    return received


def test_published_orders_reach_the_consumer_in_order(connect, queue, valid_order):
    from eligibilite_livraison.infrastructure.rabbitmq.consumer import RabbitMqOrderEventConsumer
    from eligibilite_livraison.infrastructure.rabbitmq.publisher import (
        RabbitMqOrderEventPublisher,
    )
    from tests.streaming_fakes import order_event

    publisher = RabbitMqOrderEventPublisher(connect, queue)
    events = [order_event(valid_order, f"CMD-{n}") for n in range(3)]
    for event in events:
        publisher.publish(event)
    publisher.close()

    received = _consume_until(RabbitMqOrderEventConsumer(connect, queue), count=3)
    assert received == events


def test_unreadable_message_ends_in_the_dead_letter_queue(connect, queue, valid_order):
    from eligibilite_livraison.infrastructure.rabbitmq.consumer import RabbitMqOrderEventConsumer
    from eligibilite_livraison.infrastructure.rabbitmq.publisher import (
        RabbitMqOrderEventPublisher,
    )
    from eligibilite_livraison.infrastructure.rabbitmq.topology import dead_letter_queue
    from tests.streaming_fakes import order_event

    publisher = RabbitMqOrderEventPublisher(connect, queue)
    publisher.publish(order_event(valid_order, "CMD-OK"))  # crée les files
    connection = connect()
    connection.channel().basic_publish(exchange="", routing_key=queue, body=b"pas du JSON")
    publisher.publish(order_event(valid_order, "CMD-OK-2"))
    publisher.close()

    received = _consume_until(RabbitMqOrderEventConsumer(connect, queue), count=2)
    assert [event.order_id for event in received] == ["CMD-OK", "CMD-OK-2"]

    channel = connection.channel()
    for _ in range(20):  # le transfert vers la file des messages morts est asynchrone
        method, _properties, body = channel.basic_get(dead_letter_queue(queue), auto_ack=True)
        if method is not None:
            break
        connection.sleep(0.25)
    assert body == b"pas du JSON"
    connection.close()

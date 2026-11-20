"""POST /v1/orders : la commande est persistée PUIS mise en file d'attente (ADR-0010)."""

import logging

import pytest

from eligibilite_livraison.domain.errors import DuplicateOrderError
from eligibilite_livraison.domain.events import OrderSource
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.infrastructure.dev.sqlite_order_store import SqliteOrderStore
from eligibilite_livraison.services.orders import OrderCollectionService
from tests.streaming_fakes import NOW, RecordingPublisher


@pytest.fixture
def store(tmp_path):
    return SqliteOrderStore(tmp_path / "orders.db")


def test_collected_order_is_stored_then_published(store, valid_order):
    publisher = RecordingPublisher()
    service = OrderCollectionService(store, publisher, clock=lambda: NOW)

    order_id = service.collect(OrderFeatures(**valid_order))

    assert store.get(order_id).order_id == order_id
    [event] = publisher.events
    assert event.order_id == order_id
    assert event.source == OrderSource.API
    assert event.delivery_date == NOW.date()


def test_order_stays_accepted_when_the_broker_is_down(store, valid_order, caplog):
    service = OrderCollectionService(store, RecordingPublisher(fail_from=1))
    with caplog.at_level(logging.ERROR):
        order_id = service.collect(OrderFeatures(order_id="CMD-42", **valid_order))
    assert order_id == "CMD-42"
    assert store.get("CMD-42")
    assert "absente du flux" in caplog.text


def test_duplicate_order_is_not_published(store, valid_order):
    publisher = RecordingPublisher()
    service = OrderCollectionService(store, publisher)
    service.collect(OrderFeatures(order_id="CMD-1", **valid_order))
    with pytest.raises(DuplicateOrderError):
        service.collect(OrderFeatures(order_id="CMD-1", **valid_order))
    assert len(publisher.events) == 1

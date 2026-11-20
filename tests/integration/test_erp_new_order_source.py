"""Lecture des nouvelles commandes de l'ERP dans MongoDB (``mongomock``), ADR-0010."""

from datetime import date

import pytest

from tests.erp_fixtures import erp_order

mongomock = pytest.importorskip("mongomock")

from eligibilite_livraison.infrastructure.mongo.erp_new_order_source import (  # noqa: E402
    MongoErpNewOrderSource,
)

DAY = date(2026, 11, 20)


@pytest.fixture
def collection():
    collection = mongomock.MongoClient()["livraison_express"]["orders"]
    collection.insert_many(
        [
            erp_order(1, date(2015, 3, 2)),  # historique d'avant les migrations
            erp_order(2, date(2025, 6, 1)),
            erp_order(3, DAY),
            erp_order(4, DAY),
            erp_order(5, date(2026, 11, 21)),
        ]
    )
    return collection


@pytest.fixture
def source(collection):
    return MongoErpNewOrderSource(collection)


def test_latest_order_date(source):
    assert source.latest_order_date() == date(2026, 11, 21)


def test_latest_order_date_of_an_empty_source():
    empty = mongomock.MongoClient()["livraison_express"]["orders"]
    assert MongoErpNewOrderSource(empty).latest_order_date() is None


def test_orders_are_read_in_id_order_from_a_day_onwards(source):
    page = source.read_after(None, limit=10, since=DAY)
    assert [dated.order.order_id for dated in page.orders] == [
        "ERP-00000003",
        "ERP-00000004",
        "ERP-00000005",
    ]
    assert page.orders[0].order_date == DAY
    assert page.last_position == "ERP-00000005"


def test_orders_are_translated_into_the_domain_vocabulary(source):
    order = source.read_after(None, limit=1, since=DAY).orders[0].order
    assert order.weather.value in {"normal", "pluie", "neige", "orage"}
    assert 0 <= order.carrier_capacity <= 1


def test_reading_resumes_after_the_position_with_paging(source):
    first = source.read_after(None, limit=2, since=None)
    assert first.last_position == "ERP-00000002"
    second = source.read_after(first.last_position, limit=2, since=None)
    assert [dated.order.order_id for dated in second.orders] == ["ERP-00000003", "ERP-00000004"]


def test_nothing_new_keeps_the_position(source):
    page = source.read_after("ERP-00000005", limit=10, since=None)
    assert page.orders == []
    assert page.last_position == "ERP-00000005"


def test_invalid_rows_are_counted_but_the_position_moves_on(collection, source):
    collection.insert_one(dict(erp_order(6, DAY), weather="tornade"))
    page = source.read_after("ERP-00000005", limit=10, since=None)
    assert page.orders == []
    assert page.rejected == 1
    assert page.last_position == "ERP-00000006"

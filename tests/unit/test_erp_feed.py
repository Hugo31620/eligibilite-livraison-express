from datetime import date, timedelta

import pytest

from eligibilite_livraison.domain.errors import EventPublicationError
from eligibilite_livraison.domain.events import OrderSource
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.services.erp_feed import ErpOrderFeed
from tests.streaming_fakes import NOW, FakeNewOrderSource, RecordingPublisher

TODAY = date(2026, 11, 20)


@pytest.fixture
def source(valid_order):
    source = FakeNewOrderSource()
    source.add(OrderFeatures(order_id="ERP-00000001", **valid_order), date(2024, 5, 1))
    source.add(OrderFeatures(order_id="ERP-00000002", **valid_order), TODAY)
    source.add(OrderFeatures(order_id="ERP-00000003", **valid_order), TODAY)
    return source


def _feed(source, publisher, page_size=500):
    return ErpOrderFeed(source, publisher, page_size=page_size, clock=lambda: NOW)


def _ids(publisher):
    return [event.order_id for event in publisher.events]


def test_feed_starts_with_the_current_day_and_skips_history(source):
    publisher = RecordingPublisher()
    feed = _feed(source, publisher)

    assert feed.poll() == 2
    assert _ids(publisher) == ["ERP-00000002", "ERP-00000003"]
    assert {event.source for event in publisher.events} == {OrderSource.ERP}
    assert {event.delivery_date for event in publisher.events} == {TODAY}
    assert feed.current_day == TODAY


def test_only_new_orders_are_published_on_the_next_poll(source, valid_order):
    publisher = RecordingPublisher()
    feed = _feed(source, publisher)
    feed.poll()

    assert feed.poll() == 0
    source.add(OrderFeatures(order_id="ERP-00000004", **valid_order), TODAY + timedelta(days=1))
    assert feed.poll() == 1
    assert _ids(publisher)[-1] == "ERP-00000004"
    assert feed.current_day == TODAY + timedelta(days=1)


def test_after_catch_up_every_new_order_is_published_whatever_its_date(source, valid_order):
    publisher = RecordingPublisher()
    feed = _feed(source, publisher)
    feed.poll()
    # Simulateur relancé : nouveaux identifiants, mais dates qui repartent en arrière.
    source.add(OrderFeatures(order_id="ERP-00000009", **valid_order), date(2026, 1, 5))
    assert feed.poll() == 1
    assert feed.current_day == date(2026, 1, 5)


def test_pages_are_read_until_the_end(source):
    publisher = RecordingPublisher()
    assert _feed(source, publisher, page_size=1).poll() == 2


def test_empty_source_publishes_nothing_until_orders_arrive(valid_order):
    source, publisher = FakeNewOrderSource(), RecordingPublisher()
    feed = _feed(source, publisher)
    assert feed.poll() == 0
    source.add(OrderFeatures(order_id="ERP-00000010", **valid_order), TODAY)
    assert feed.poll() == 1


def test_invalid_erp_rows_are_skipped_and_never_read_again(source):
    source.invalid_ids = {"ERP-00000003"}
    publisher = RecordingPublisher()
    feed = _feed(source, publisher)

    assert feed.poll() == 1
    assert feed.position == "ERP-00000003"
    assert feed.poll() == 0


def test_failed_publication_resumes_exactly_where_it_stopped(source):
    failing = RecordingPublisher(fail_from=2)
    feed = _feed(source, failing)

    with pytest.raises(EventPublicationError):
        feed.poll()
    assert feed.position == "ERP-00000002"

    failing._fail_from = None  # le courtier revient
    assert feed.poll() == 1
    assert _ids(failing) == ["ERP-00000002", "ERP-00000003"]


def test_page_size_must_be_positive(source):
    with pytest.raises(ValueError, match="page_size"):
        ErpOrderFeed(source, RecordingPublisher(), page_size=0)

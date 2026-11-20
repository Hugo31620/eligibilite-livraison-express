from datetime import date

import pytest
from pydantic import ValidationError

from eligibilite_livraison.domain.events import OrderReceived, OrderSource
from eligibilite_livraison.domain.order import OrderFeatures
from tests.streaming_fakes import NOW, order_event


def test_event_survives_a_round_trip_through_json(valid_order):
    event = order_event(valid_order)
    assert OrderReceived.model_validate_json(event.model_dump_json()) == event
    assert event.order_id == "CMD-000001"


def test_message_carries_a_schema_version_and_a_type(valid_order):
    payload = order_event(valid_order).model_dump(mode="json")
    assert payload["schema_version"] == 1
    assert payload["event_type"] == "order.received"


def test_event_without_order_id_is_refused(valid_order):
    with pytest.raises(ValidationError, match="identifiée"):
        OrderReceived(
            source=OrderSource.API,
            delivery_date=date(2026, 11, 20),
            occurred_at=NOW,
            order=OrderFeatures(**valid_order),
        )


@pytest.mark.parametrize(
    "tamper",
    [
        lambda payload: payload.update(schema_version=2),
        lambda payload: payload.update(source="crm"),
        lambda payload: payload.update(unexpected="x"),
        lambda payload: payload["order"].update(hour=99),
    ],
)
def test_unknown_or_invalid_messages_are_refused(valid_order, tamper):
    payload = order_event(valid_order).model_dump(mode="json")
    tamper(payload)
    with pytest.raises(ValidationError):
        OrderReceived.model_validate(payload)

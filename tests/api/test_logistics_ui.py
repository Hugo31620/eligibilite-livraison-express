"""Interface du logisticien : flux → tableau → navigateur (ADR-0010)."""

import pytest
from fastapi.testclient import TestClient

from eligibilite_livraison.infrastructure.dev.file_model_repository import FileModelRepository
from eligibilite_livraison.logistics_ui.app import LogisticsContainer, create_app
from eligibilite_livraison.services.logistics import DeliveryBoard
from eligibilite_livraison.services.predictor import PredictorProvider
from tests.conftest import MODEL_VERSION
from tests.streaming_fakes import ListConsumer, order_event


@pytest.fixture
def consumer(valid_order, hard_order):
    return ListConsumer(
        [
            order_event(valid_order, "CMD-EASY"),
            order_event(hard_order, "CMD-HARD"),
            order_event(valid_order, "CMD-EASY"),  # relivraison : pas de doublon
        ]
    )


@pytest.fixture
def container(artifacts_dir, consumer):
    return LogisticsContainer(
        predictors=PredictorProvider(FileModelRepository(artifacts_dir), MODEL_VERSION, 0.5),
        board=DeliveryBoard(),
        consumer=consumer,
    )


@pytest.fixture
def client(container, consumer):
    with TestClient(create_app(container)) as test_client:
        assert consumer.delivered.wait(10), "le flux n'a pas été consommé"
        yield test_client


def test_streamed_orders_appear_on_the_board(client):
    board = client.get("/api/board").json()
    assert board["day"] == "2026-11-20"
    lanes = {task["order_id"]: task["lane"] for task in board["tasks"]}
    assert lanes == {"CMD-EASY": "express", "CMD-HARD": "standard"}
    assert board["summary"]["total"] == 2
    assert board["summary"]["out_of_stock"] == 1


def test_logistician_marks_an_order_as_prepared(client):
    response = client.post("/api/tasks/CMD-EASY/prepared", json={"prepared": True})
    assert response.status_code == 200
    assert response.json()["prepared"] is True
    assert client.get("/api/board").json()["summary"]["prepared"] == 1


def test_unknown_order_cannot_be_prepared(client):
    response = client.post("/api/tasks/CMD-INCONNUE/prepared", json={"prepared": True})
    assert response.status_code == 404


def test_another_day_can_be_displayed(client):
    board = client.get("/api/board", params={"day": "2026-01-01"}).json()
    assert board["tasks"] == []
    assert board["days"] == ["2026-11-20"]


def test_page_and_probes(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "EventSource" in page.text
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/health/ready").json()["checks"] == {"model": True, "consumer": True}


def test_no_api_documentation_is_exposed(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_stream_ends_cleanly_when_the_service_stops(container, client):
    container.board.close()
    response = client.get("/api/stream")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")


def test_not_ready_without_model(tmp_path):
    container = LogisticsContainer(
        predictors=PredictorProvider(FileModelRepository(tmp_path), MODEL_VERSION, 0.5),
        board=DeliveryBoard(),
        consumer=ListConsumer([]),
    )
    with TestClient(create_app(container)) as test_client:
        response = test_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"]["model"] is False


def test_logistics_exposes_metrics_and_trace_ids(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "express_app_info" in response.text
    assert "http_requests_total" in response.text
    assert len(client.get("/api/board").headers["X-Trace-Id"]) == 32

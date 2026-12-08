"""Observabilité de l'API : /metrics, X-Trace-Id, métriques HTTP et suivi du modèle."""

from prometheus_client import REGISTRY

from eligibilite_livraison import __version__
from tests.conftest import MODEL_VERSION

TRACEPARENT = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"


def _value(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


def test_metrics_are_exposed_in_prometheus_format(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "express_app_info" in response.text
    assert _value("express_app_info", version=__version__, env="dev") == 1


def test_metrics_endpoint_is_not_part_of_the_public_contract(client):
    assert "/metrics" not in client.get("/openapi.json").json()["paths"]


def test_every_response_carries_a_trace_id(client):
    response = client.get("/health")
    assert len(response.headers["X-Trace-Id"]) == 32


def test_incoming_trace_context_is_continued(client):
    response = client.get("/health", headers={"traceparent": TRACEPARENT})
    assert response.headers["X-Trace-Id"] == "0af7651916cd43dd8448eb211c80319c"


def test_http_metrics_use_the_route_template_not_the_raw_path(client):
    labels = {"method": "GET", "route": "/v1/orders/{order_id}", "status": "404"}
    before = _value("http_requests_total", **labels)
    client.get("/v1/orders/CMD-INCONNUE")
    assert _value("http_requests_total", **labels) == before + 1
    assert (
        REGISTRY.get_sample_value(
            "http_requests_total", {**labels, "route": "/v1/orders/CMD-INCONNUE"}
        )
        is None
    )


def test_request_latency_is_measured(client, valid_order):
    labels = {"method": "POST", "route": "/v1/predictions"}
    before = _value("http_request_duration_seconds_count", **labels)
    client.post("/v1/predictions", json=valid_order)
    assert _value("http_request_duration_seconds_count", **labels) == before + 1


def test_unknown_paths_share_a_single_series(client):
    labels = {"method": "GET", "route": "<non_routée>", "status": "404"}
    before = _value("http_requests_total", **labels)
    client.get("/wp-admin/install.php")
    client.get("/.env")
    assert _value("http_requests_total", **labels) == before + 2


def test_predictions_are_counted_by_decision(client, valid_order, hard_order):
    oui = {"model_version": MODEL_VERSION, "decision": "oui"}
    non = {"model_version": MODEL_VERSION, "decision": "non"}
    before_oui, before_non = (
        _value("express_predictions_total", **oui),
        _value("express_predictions_total", **non),
    )
    client.post("/v1/predictions", json=valid_order)
    client.post("/v1/predictions", json=hard_order)
    assert _value("express_predictions_total", **oui) == before_oui + 1
    assert _value("express_predictions_total", **non) == before_non + 1


def test_loaded_model_and_its_training_metrics_are_published(client):
    assert _value("express_model_info", model_version=MODEL_VERSION) == 1
    roc_auc = _value("express_model_training_metric", model_version=MODEL_VERSION, metric="roc_auc")
    assert 0.5 < roc_auc <= 1


def test_feature_drift_is_published_once_the_window_is_full(client, valid_order):
    client.post("/v1/predictions/batch", json={"orders": [valid_order] * 150})
    window = _value("express_drift_window_orders", model_version=MODEL_VERSION)
    assert window >= 150
    # 150 commandes identiques : distribution très éloignée de l'entraînement.
    psi = _value("express_feature_drift_psi", model_version=MODEL_VERSION, feature="distance_km")
    assert psi > 0.2


def test_access_log_carries_the_trace_id(client, caplog):
    with caplog.at_level("INFO", logger="eligibilite_livraison.access"):
        response = client.get("/v1/model", headers={"traceparent": TRACEPARENT})
    [record] = [r for r in caplog.records if r.name == "eligibilite_livraison.access"]
    assert record.http_route == "/v1/model"
    assert record.http_status == response.status_code
    assert record.trace_id == "0af7651916cd43dd8448eb211c80319c"


def test_health_probes_are_not_logged_at_info_level(client, caplog):
    with caplog.at_level("INFO", logger="eligibilite_livraison.access"):
        client.get("/health")
    assert not [r for r in caplog.records if r.name == "eligibilite_livraison.access"]

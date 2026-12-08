from pathlib import Path

import pytest

from eligibilite_livraison.config import Settings
from eligibilite_livraison.domain.errors import ConfigurationError, InvalidModelVersionError


def test_defaults_without_environment():
    settings = Settings.from_env({})
    assert settings.env == "dev"
    assert settings.model_version == "1.0.0"
    assert settings.prediction_threshold == 0.5


def test_environment_overrides_defaults():
    settings = Settings.from_env(
        {
            "APP_ENV": "dev",
            "MODEL_VERSION": "2.1.0",
            "ARTIFACTS_DIR": "/srv/models",
            "ORDERS_DB_PATH": "/srv/orders.db",
            "PREDICTION_THRESHOLD": "0.7",
        }
    )
    assert settings.model_version == "2.1.0"
    assert settings.artifacts_dir == Path("/srv/models")
    assert settings.prediction_threshold == 0.7


@pytest.mark.parametrize("threshold", ["1.5", "-0.1", "abc"])
def test_invalid_threshold_is_rejected(threshold):
    with pytest.raises(ConfigurationError):
        Settings.from_env({"PREDICTION_THRESHOLD": threshold})


@pytest.mark.parametrize("version", ["latest", "1.0", "../1.0.0", ""])
def test_invalid_model_version_is_rejected(version):
    with pytest.raises(InvalidModelVersionError):
        Settings.from_env({"MODEL_VERSION": version})


def test_security_settings():
    settings = Settings.from_env(
        {"API_KEYS_FILE": "/run/secrets/keys.json", "EXPOSE_API_DOCS": "false"}
    )
    assert settings.api_keys_file == Path("/run/secrets/keys.json")
    assert settings.expose_api_docs is False
    assert Settings.from_env({}).expose_api_docs is True


def test_invalid_boolean_is_rejected():
    with pytest.raises(ConfigurationError):
        Settings.from_env({"EXPOSE_API_DOCS": "peut-etre"})


def test_mongo_settings_come_from_the_environment():
    settings = Settings.from_env(
        {
            "APP_ENV": "test",
            "MONGO_URI": "mongodb://user:secret@mongo:27017",
            "MONGO_DATABASE": "analytique",
            "TRAINING_MIN_ROWS": "50",
        }
    )
    assert settings.mongo_database == "analytique"
    assert settings.mongo_source_collection == "orders"
    assert settings.mongo_orders_collection == "api_orders"
    assert settings.training_min_rows == 50


def test_mongo_uri_never_appears_in_the_settings_repr():
    settings = Settings.from_env({"MONGO_URI": "mongodb://user:Mdp-T0p-Confidentiel@mongo:27017"})
    assert "Mdp-T0p-Confidentiel" not in repr(settings)


def test_the_application_can_never_write_into_the_erp_collection():
    with pytest.raises(ConfigurationError, match="MONGO_ORDERS_COLLECTION"):
        Settings.from_env({"MONGO_ORDERS_COLLECTION": "orders"})


@pytest.mark.parametrize(
    "name",
    ["SYNTHETIC_ROWS", "TRAINING_MIN_ROWS", "RETRAIN_MIN_NEW_ORDERS", "RETRAIN_INTERVAL_MINUTES"],
)
@pytest.mark.parametrize("value", ["abc", "0"])
def test_invalid_row_counts_are_rejected(name, value):
    with pytest.raises(ConfigurationError):
        Settings.from_env({name: value})


def test_streaming_is_disabled_without_a_broker_url():
    settings = Settings.from_env({"RABBITMQ_URL": ""})
    assert settings.rabbitmq_url is None
    assert settings.rabbitmq_queue == "orders.incoming"
    with pytest.raises(ConfigurationError, match="RABBITMQ_URL"):
        settings.require_rabbitmq_url()


def test_streaming_settings_come_from_the_environment():
    settings = Settings.from_env(
        {
            "RABBITMQ_URL": "amqp://user:Secret-Courtier@rabbitmq:5672/%2F",
            "RABBITMQ_QUEUE": "orders.test",
            "ERP_FEED_INTERVAL_SECONDS": "2",
            "LOGISTICS_DAYS_KEPT": "3",
        }
    )
    assert settings.require_rabbitmq_url().startswith("amqp://")
    assert settings.rabbitmq_queue == "orders.test"
    assert (settings.erp_feed_interval_seconds, settings.logistics_days_kept) == (2, 3)
    assert "Secret-Courtier" not in repr(settings)


@pytest.mark.parametrize("name", ["ERP_FEED_INTERVAL_SECONDS", "LOGISTICS_DAYS_KEPT"])
def test_invalid_streaming_counts_are_rejected(name):
    with pytest.raises(ConfigurationError):
        Settings.from_env({name: "0"})


def test_empty_queue_name_is_rejected():
    with pytest.raises(ConfigurationError, match="RABBITMQ_QUEUE"):
        Settings.from_env({"RABBITMQ_QUEUE": " "})


# ───────────────────────── observabilité (ADR-0011 à 0014) ─────────────────────────
def test_observability_settings_from_environment():
    settings = Settings.from_env(
        {
            "LOG_LEVEL": "debug",
            "LOG_FORMAT": "JSON",
            "LOG_FILE": "/app/logs/api.log",
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://jaeger:4318",
            "TRACE_SAMPLE_RATIO": "0.25",
            "METRICS_PORT": "9100",
            "DRIFT_WINDOW_SIZE": "1000",
        }
    )
    assert settings.log_level == "DEBUG"
    assert settings.log_format == "json"
    assert settings.log_file == Path("/app/logs/api.log")
    assert settings.otlp_endpoint == "http://jaeger:4318"
    assert settings.trace_sample_ratio == 0.25
    assert settings.metrics_port == 9100
    assert settings.drift_window_size == 1000


def test_observability_is_quiet_by_default():
    settings = Settings.from_env({})
    assert settings.log_format == "text"
    assert settings.log_file is None
    assert settings.otlp_endpoint is None  # aucune trace exportée en dev
    assert settings.metrics_port is None


@pytest.mark.parametrize(
    "environ",
    [
        {"LOG_FORMAT": "xml"},
        {"LOG_LEVEL": "bavard"},
        {"TRACE_SAMPLE_RATIO": "1.5"},
        {"TRACE_SAMPLE_RATIO": "beaucoup"},
        {"METRICS_PORT": "70000"},
        {"DRIFT_WINDOW_SIZE": "0"},
    ],
)
def test_invalid_observability_settings_are_rejected(environ):
    with pytest.raises(ConfigurationError):
        Settings.from_env(environ)

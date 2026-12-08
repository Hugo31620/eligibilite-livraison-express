import json
import logging

import pytest
from opentelemetry import trace
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

from eligibilite_livraison import __version__
from eligibilite_livraison.config import Settings
from eligibilite_livraison.observability.logs import (
    JsonFormatter,
    TraceContextFilter,
    configure_logging,
)
from eligibilite_livraison.observability.tracing import current_trace_ids

TRACE_ID = 0x0AF7651916CD43DD8448EB211C80319C
SPAN_ID = 0xB7AD6B7169203331


def _record(message="Commande %s reçue", args=("CMD-1",), **extra):
    record = logging.makeLogRecord(
        {
            "name": "test",
            "levelno": logging.INFO,
            "levelname": "INFO",
            "msg": message,
            "args": args,
            **extra,
        }
    )
    TraceContextFilter().filter(record)
    return record


@pytest.fixture
def in_span():
    context = SpanContext(TRACE_ID, SPAN_ID, is_remote=False, trace_flags=TraceFlags(1))
    with trace.use_span(NonRecordingSpan(context)):
        yield


@pytest.fixture
def restore_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in list(root.handlers):
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


def test_json_line_has_the_minimal_fields():
    line = json.loads(JsonFormatter("express-api", "test").format(_record()))
    assert line["message"] == "Commande CMD-1 reçue"
    assert line["level"] == "INFO"
    assert line["service"] == "express-api"
    assert line["version"] == __version__
    assert line["env"] == "test"
    assert line["@timestamp"].endswith("+00:00")
    assert "trace_id" not in line  # hors requête : pas de champ vide


def test_extra_fields_become_json_fields():
    record = _record(event_type="ml.drift", psi=0.31, metrics={"roc_auc": 0.9})
    line = json.loads(JsonFormatter("svc", "dev").format(record))
    assert line["event_type"] == "ml.drift"
    assert line["psi"] == 0.31
    assert line["metrics"] == {"roc_auc": 0.9}


def test_exceptions_are_kept_in_a_single_json_line():
    try:
        raise RuntimeError("boum")
    except RuntimeError:
        import sys

        record = _record(exc_info=sys.exc_info())
    formatted = JsonFormatter("svc", "dev").format(record)
    assert "\n" not in formatted
    assert "RuntimeError: boum" in json.loads(formatted)["exception"]


def test_trace_context_is_added_inside_a_span(in_span):
    assert current_trace_ids() == (f"{TRACE_ID:032x}", f"{SPAN_ID:016x}")
    line = json.loads(JsonFormatter("svc", "dev").format(_record()))
    assert line["trace_id"] == f"{TRACE_ID:032x}"
    assert line["span_id"] == f"{SPAN_ID:016x}"


def test_no_trace_outside_a_span():
    assert current_trace_ids() is None


def test_log_file_is_json_even_when_the_console_is_text(tmp_path, restore_logging):
    log_file = tmp_path / "logs" / "api.log"
    configure_logging(Settings(log_format="text", log_file=log_file), "express-api")

    logging.getLogger("eligibilite_livraison.test").info("bonjour", extra={"event_type": "test"})

    [line] = log_file.read_text(encoding="utf-8").splitlines()
    assert json.loads(line)["event_type"] == "test"


def test_configuration_is_idempotent(tmp_path, restore_logging):
    settings = Settings(log_format="json", log_file=tmp_path / "app.log")
    before = len(logging.getLogger().handlers)
    configure_logging(settings, "svc")
    configure_logging(settings, "svc")
    assert len(logging.getLogger().handlers) == before + 2  # console + fichier, une seule fois


def test_debug_messages_are_filtered_by_level(tmp_path, restore_logging):
    log_file = tmp_path / "app.log"
    configure_logging(Settings(log_level="WARNING", log_file=log_file), "svc")
    logging.getLogger("eligibilite_livraison.test").info("bruit")
    assert log_file.read_text(encoding="utf-8") == ""

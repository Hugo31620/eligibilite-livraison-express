"""Journaux applicatifs (ADR-0013).

- **JSON sur une ligne** (log structuré) dans les conteneurs : Logstash l'indexe sans « grok » ;
- **texte** en développement : lisible dans un terminal ;
- chaque ligne porte le ``trace_id`` / ``span_id`` de la requête en cours : depuis Kibana, on
  ouvre la trace correspondante dans Jaeger (corrélation métriques ↔ traces ↔ logs) ;
- copie facultative dans un fichier **tournant** (``LOG_FILE``, 10 Mo × 5) : le volume de
  journaux est borné, quoi qu'il arrive.

Les champs ajoutés avec ``logger.info(..., extra={...})`` deviennent des champs JSON.
"""

import json
import logging
import logging.handlers
import sys
from datetime import datetime, timezone
from typing import Any

from eligibilite_livraison import __version__
from eligibilite_livraison.config import Settings
from eligibilite_livraison.observability.tracing import current_trace_ids

_TEXT_FORMAT = "%(asctime)s %(levelname)s %(name)s [trace=%(trace_id)s]: %(message)s"
_FILE_MAX_BYTES = 10 * 1024 * 1024
_FILE_BACKUPS = 5
# Attributs internes d'un LogRecord : tout le reste vient de « extra » et part dans le JSON.
_RECORD_ATTRIBUTES = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "taskName",
    "trace_id",
    "span_id",
}
_MARKER = "_express_handler"


class TraceContextFilter(logging.Filter):
    """Ajoute ``trace_id`` et ``span_id`` (vides hors requête) à chaque enregistrement."""

    def filter(self, record: logging.LogRecord) -> bool:
        ids = current_trace_ids()
        record.trace_id, record.span_id = ids if ids else ("", "")
        return True


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str, env: str) -> None:
        super().__init__()
        self._static = {"service": service, "version": __version__, "env": env}

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "@timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            **self._static,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("trace_id", "span_id"):
            if getattr(record, key, ""):
                payload[key] = getattr(record, key)
        for key, value in vars(record).items():
            if key not in _RECORD_ATTRIBUTES and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(settings: Settings, service: str) -> None:
    """Configure la racine des journaux. Idempotent : peut être rappelé (tests, rechargement)."""
    root = logging.getLogger()
    for handler in [h for h in root.handlers if getattr(h, _MARKER, False)]:
        root.removeHandler(handler)
        handler.close()

    json_formatter = JsonFormatter(service, settings.env)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(
        json_formatter if settings.log_format == "json" else logging.Formatter(_TEXT_FORMAT)
    )
    handlers: list[logging.Handler] = [console]
    if settings.log_file is not None:
        settings.log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            settings.log_file, maxBytes=_FILE_MAX_BYTES, backupCount=_FILE_BACKUPS, encoding="utf-8"
        )
        file_handler.setFormatter(json_formatter)  # toujours JSON : destiné à Logstash
        handlers.append(file_handler)

    trace_filter = TraceContextFilter()
    for handler in handlers:
        handler.addFilter(trace_filter)
        setattr(handler, _MARKER, True)
        root.addHandler(handler)
    root.setLevel(settings.log_level.upper())

    # uvicorn installe ses propres sorties texte : on les renvoie vers la racine (même format).
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # Le journal d'accès d'uvicorn ferait doublon avec celui du middleware (avec trace_id).
    logging.getLogger("uvicorn.access").disabled = True

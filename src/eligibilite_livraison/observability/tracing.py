"""Traces distribuées avec OpenTelemetry (ADR-0012).

Le code n'utilise que l'**API** OpenTelemetry (``opentelemetry-api``), indépendante de l'outil
d'analyse. Au démarrage, le **SDK** génère les identifiants de trace (corrélation des journaux)
et, si ``OTEL_EXPORTER_OTLP_ENDPOINT`` est défini, exporte les spans en OTLP/HTTP vers Jaeger.

Le contexte de trace (en-tête W3C ``traceparent``) traverse :
HTTP (client → proxy → API) et RabbitMQ (en-têtes AMQP, API / flux ERP → logistique).
"""

import logging
from collections.abc import Mapping, MutableMapping

from opentelemetry import propagate, trace
from opentelemetry.context import Context

from eligibilite_livraison import __version__
from eligibilite_livraison.config import Settings

logger = logging.getLogger(__name__)

TRACER_NAME = "eligibilite_livraison"
_configured = False


def configure_tracing(settings: Settings, service: str) -> bool:
    """Installe le fournisseur de traces du processus (une seule fois). Retourne True si actif."""
    global _configured
    if _configured:
        return True
    try:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
    except ImportError:  # pragma: no cover - le SDK fait partie des dépendances
        logger.warning("SDK OpenTelemetry absent : traces désactivées")
        return False

    provider = TracerProvider(
        resource=Resource.create(
            {
                "service.name": service,
                "service.version": __version__,
                "deployment.environment": settings.env,
            }
        ),
        # Échantillonnage en tête, mais on suit toujours la décision de l'appelant.
        sampler=ParentBased(TraceIdRatioBased(settings.trace_sample_ratio)),
    )
    if settings.otlp_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        endpoint = f"{settings.otlp_endpoint.rstrip('/')}/v1/traces"
        # Export par lots, en tâche de fond : une panne de Jaeger ne ralentit pas les requêtes.
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        logger.info("Traces exportées en OTLP vers %s", endpoint)
    trace.set_tracer_provider(provider)
    _configured = True
    return True


def get_tracer() -> trace.Tracer:
    return trace.get_tracer(TRACER_NAME, __version__)


def current_trace_ids() -> tuple[str, str] | None:
    """``(trace_id, span_id)`` en hexadécimal du span courant, ``None`` hors trace."""
    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        return None
    return format(context.trace_id, "032x"), format(context.span_id, "016x")


def inject_context(carrier: MutableMapping[str, str]) -> MutableMapping[str, str]:
    """Ajoute ``traceparent`` (et ``tracestate``) du contexte courant au ``carrier``."""
    propagate.inject(carrier)
    return carrier


def extract_context(carrier: Mapping[str, object] | None) -> Context:
    """Contexte parent transmis par l'appelant (en-têtes HTTP ou AMQP)."""
    headers = {str(key).lower(): str(value) for key, value in (carrier or {}).items()}
    return propagate.extract(headers)

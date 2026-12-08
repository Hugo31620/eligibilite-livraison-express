"""Middleware HTTP d'observabilité : une requête = un span + des métriques + une ligne de journal.

Middleware ASGI « pur » (et non ``BaseHTTPMiddleware``) : il ne met pas les réponses en tampon,
donc le flux Server-Sent Events du logisticien n'est pas bloqué.

La réponse porte l'en-tête ``X-Trace-Id`` : un client qui signale une erreur donne cet
identifiant, qui retrouve sa trace dans Jaeger et ses journaux dans Kibana.
"""

import logging
import time
from uuid import uuid4

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from starlette.datastructures import MutableHeaders
from starlette.routing import Match
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from eligibilite_livraison.observability.metrics import (
    HTTP_DURATION,
    HTTP_IN_PROGRESS,
    HTTP_REQUESTS,
)
from eligibilite_livraison.observability.tracing import (
    current_trace_ids,
    extract_context,
    get_tracer,
)

access_logger = logging.getLogger("eligibilite_livraison.access")

UNMATCHED_ROUTE = "<non_routée>"
# Sondes et collecte : appelées en boucle, journalisées en DEBUG seulement (volume des logs).
_QUIET_PATHS = frozenset({"/health", "/health/ready", "/metrics"})


class ObservabilityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope["method"]
        parent = extract_context(
            {key.decode("latin-1"): value.decode("latin-1") for key, value in scope["headers"]}
        )
        response: dict[str, object] = {"status": 500, "streaming": False}
        started = time.perf_counter()

        with get_tracer().start_as_current_span(
            method, context=parent, kind=SpanKind.SERVER, record_exception=True
        ) as span:
            ids = current_trace_ids()
            trace_id = ids[0] if ids else uuid4().hex

            async def send_with_trace_id(message: Message) -> None:
                if message["type"] == "http.response.start":
                    response["status"] = message["status"]
                    message.setdefault("headers", [])  # facultatif selon la norme ASGI
                    headers = MutableHeaders(scope=message)
                    headers.append("X-Trace-Id", trace_id)
                    content_type = headers.get("content-type", "")
                    response["streaming"] = content_type.startswith("text/event-stream")
                await send(message)

            HTTP_IN_PROGRESS.inc()
            try:
                await self.app(scope, receive, send_with_trace_id)
            finally:
                HTTP_IN_PROGRESS.dec()
                self._record(scope, span, method, response, time.perf_counter() - started)

    def _record(
        self,
        scope: Scope,
        span: trace.Span,
        method: str,
        response: dict[str, object],
        duration: float,
    ) -> None:
        status = int(response["status"])  # type: ignore[call-overload]
        route = route_template(scope)
        span.update_name(f"{method} {route}")
        span.set_attributes(
            {
                "http.request.method": method,
                "http.route": route,
                "http.response.status_code": status,
            }
        )
        if status >= 500:
            span.set_status(Status(StatusCode.ERROR))

        HTTP_REQUESTS.labels(method=method, route=route, status=str(status)).inc()
        # Un flux SSE dure des heures : il fausserait les percentiles de latence.
        if not response["streaming"]:
            HTTP_DURATION.labels(method=method, route=route).observe(duration)

        level = logging.DEBUG if scope["path"] in _QUIET_PATHS else logging.INFO
        if status >= 500:
            level = logging.ERROR
        # Ni IP ni corps de requête : données personnelles et volume (ADR-0013).
        access_logger.log(
            level,
            "%s %s %d",
            method,
            route,
            status,
            extra={
                "event_type": "http.request",
                "http_method": method,
                "http_route": route,
                "http_status": status,
                "duration_ms": round(duration * 1000, 3),
            },
        )


def route_template(scope: Scope) -> str:
    """Modèle de route (``/v1/orders/{order_id}``), jamais le chemin brut (cardinalité)."""
    route = scope.get("route")
    if route is None:
        app = scope.get("app")
        for candidate in getattr(getattr(app, "router", None), "routes", ()):
            match, _ = candidate.matches(scope)
            if match is Match.FULL:
                route = candidate
                break
    return getattr(route, "path", None) or UNMATCHED_ROUTE

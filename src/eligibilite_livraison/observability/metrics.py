"""Métriques Prometheus (ADR-0011, ADR-0014).

Une métrique = une série temporelle numérique, peu coûteuse : c'est elle qui **alerte**.
Les traces et les journaux servent ensuite à **identifier** la cause.

Règle de cardinalité : jamais d'identifiant de commande, d'IP ni de chemin brut en étiquette
(une série par valeur !), seulement des valeurs bornées : route *modèle*, statut, version.

Les métriques sont exposées en texte sur ``GET /metrics`` (API et logistique, non routé par
le proxy : réseau interne uniquement) ou sur ``METRICS_PORT`` pour les CLI ``--watch``.
"""

import logging

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    start_http_server,
)
from starlette.requests import Request
from starlette.responses import Response

from eligibilite_livraison import __version__

logger = logging.getLogger(__name__)

# Bornes alignées sur les SLO (ADR-0011) : 200 ms doit être une borne exacte.
_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 1.0, 2.5, 5.0)
_PROBABILITY_BUCKETS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
_DELAY_BUCKETS = (0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 300.0, 900.0)

# ───────────────────────────── service (SLI) ─────────────────────────────
APP_INFO = Gauge("express_app_info", "Version du service en cours d'exécution", ["version", "env"])
HTTP_REQUESTS = Counter("http_requests", "Requêtes HTTP traitées", ["method", "route", "status"])
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "Durée de traitement des requêtes HTTP",
    ["method", "route"],
    buckets=_LATENCY_BUCKETS,
)
HTTP_IN_PROGRESS = Gauge("http_requests_in_progress", "Requêtes HTTP en cours")

# ─────────────────────────── modèle (ADR-0014) ───────────────────────────
MODEL_INFO = Gauge("express_model_info", "Modèle chargé (valeur 1)", ["model_version"])
MODEL_TRAINING_METRIC = Gauge(
    "express_model_training_metric",
    "Métrique du modèle mesurée à l'entraînement (jeu de test)",
    ["model_version", "metric"],
)
PREDICTIONS = Counter("express_predictions", "Prédictions rendues", ["model_version", "decision"])
PREDICTION_PROBABILITY = Histogram(
    "express_prediction_probability",
    "Probabilité d'éligibilité express prédite",
    ["model_version"],
    buckets=_PROBABILITY_BUCKETS,
)
INFERENCE_DURATION = Histogram(
    "express_model_inference_seconds",
    "Durée d'un appel au modèle (une commande ou un lot)",
    ["model_version"],
    buckets=_LATENCY_BUCKETS,
)
FEATURE_DRIFT = Gauge(
    "express_feature_drift_psi",
    "PSI de la variable sur la fenêtre glissante vs l'entraînement",
    ["model_version", "feature"],
)
DRIFT_WINDOW = Gauge(
    "express_drift_window_orders", "Commandes dans la fenêtre de dérive", ["model_version"]
)
MODEL_EVALUATION = Gauge(
    "express_model_evaluation_metric",
    "Métrique du modèle recalculée sur les commandes récentes étiquetées (vérité terrain)",
    ["model_version", "metric"],
)
EVALUATED_ORDERS = Gauge(
    "express_model_evaluation_orders",
    "Commandes étiquetées utilisées pour la dernière évaluation",
    ["model_version"],
)
RETRAINING_RUNS = Counter("express_retraining_runs", "Vérifications de réentraînement", ["outcome"])

# ───────────────────────── flux temps réel (ADR-0010) ─────────────────────────
EVENTS_PUBLISHED = Counter(
    "express_events_published", "Événements publiés dans RabbitMQ", ["outcome"]
)
EVENTS_CONSUMED = Counter(
    "express_events_consumed",
    "Événements consommés, par sort du message (ack, requeue, dead_letter)",
    ["outcome"],
)
EVENT_DELIVERY_DELAY = Histogram(
    "express_event_delivery_delay_seconds",
    "Délai entre l'arrivée d'une commande et son affichage chez le logisticien",
    buckets=_DELAY_BUCKETS,
)
ERP_FEED_POLLS = Counter("express_erp_feed_polls", "Passages du flux ERP", ["outcome"])


def register_app_info(env: str) -> None:
    APP_INFO.labels(version=__version__, env=env).set(1)


def metrics_endpoint(_: Request) -> Response:
    """``GET /metrics`` : format texte de Prometheus (CPU, mémoire du processus compris)."""
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


def serve_metrics(port: int | None) -> None:
    """Expose ``/metrics`` dans un fil dédié (processus sans serveur HTTP : CLI ``--watch``)."""
    if port is None:
        return
    start_http_server(port)
    logger.info("Métriques Prometheus exposées sur le port %d", port)

"""Suivi du modèle en production avec Prometheus (ADR-0014).

Sans attendre la vérité terrain, on suit en continu :

- le **volume** et la **répartition des décisions** (oui / non) par version de modèle ;
- la **distribution des probabilités** (un modèle qui ne répond plus que 0,5 est suspect) ;
- la **durée d'inférence** ;
- la **dérive** de chaque variable (PSI sur une fenêtre glissante des dernières commandes).

La performance réelle (ROC AUC, rappel…) n'est connue qu'a posteriori : elle est recalculée
par l'orchestrateur de réentraînement (``ml/evaluation.py``).
"""

import logging
import threading
from collections.abc import Sequence

from eligibilite_livraison.abstractions.prediction_observer import PredictionObserver
from eligibilite_livraison.domain.model_artifact import ModelMetadata
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.domain.prediction import Prediction
from eligibilite_livraison.ml.drift import PSI_SEVERE, DriftMonitor
from eligibilite_livraison.observability.metrics import (
    DRIFT_WINDOW,
    FEATURE_DRIFT,
    INFERENCE_DURATION,
    MODEL_INFO,
    MODEL_TRAINING_METRIC,
    PREDICTION_PROBABILITY,
    PREDICTIONS,
)

logger = logging.getLogger(__name__)


class PrometheusPredictionObserver(PredictionObserver):
    def __init__(self, drift_window_size: int, drift_min_rows: int = 100) -> None:
        self._window_size = drift_window_size
        self._min_rows = drift_min_rows
        self._monitors: dict[str, DriftMonitor] = {}
        self._severe: set[str] = set()
        self._lock = threading.Lock()

    def model_loaded(self, metadata: ModelMetadata) -> None:
        version = metadata.model_version
        MODEL_INFO.labels(model_version=version).set(1)
        for name, value in metadata.metrics.items():
            MODEL_TRAINING_METRIC.labels(model_version=version, metric=name).set(value)
        if metadata.reference_profile is None:
            logger.warning(
                "Modèle %s sans profil de référence (antérieur à la v1.3.0) : "
                "dérive non calculée. Réentraîner pour l'activer.",
                version,
            )

    def predictions_made(
        self,
        metadata: ModelMetadata,
        orders: Sequence[OrderFeatures],
        predictions: Sequence[Prediction],
        inference_seconds: float,
    ) -> None:
        version = metadata.model_version
        INFERENCE_DURATION.labels(model_version=version).observe(inference_seconds)
        probability = PREDICTION_PROBABILITY.labels(model_version=version)
        for prediction in predictions:
            PREDICTIONS.labels(model_version=version, decision=prediction.decision).inc()
            probability.observe(prediction.probability)
        self._update_drift(metadata, orders)

    def _update_drift(self, metadata: ModelMetadata, orders: Sequence[OrderFeatures]) -> None:
        monitor = self._monitor(metadata)
        if monitor is None:
            return
        version = metadata.model_version
        monitor.add(order.feature_values() for order in orders)
        DRIFT_WINDOW.labels(model_version=version).set(monitor.size)
        psi = monitor.psi()
        if psi is None:
            return
        for feature, value in psi.items():
            FEATURE_DRIFT.labels(model_version=version, feature=feature).set(value)
        self._log_new_severe_drifts(version, psi)

    def _monitor(self, metadata: ModelMetadata) -> DriftMonitor | None:
        if metadata.reference_profile is None:
            return None
        with self._lock:
            monitor = self._monitors.get(metadata.model_version)
            if monitor is None:
                monitor = DriftMonitor(
                    metadata.reference_profile, self._window_size, self._min_rows
                )
                self._monitors[metadata.model_version] = monitor
            return monitor

    def _log_new_severe_drifts(self, version: str, psi: dict[str, float]) -> None:
        """Une ligne au passage du seuil, pas une par prédiction (volume des journaux)."""
        severe = {feature for feature, value in psi.items() if value > PSI_SEVERE}
        with self._lock:
            appeared, self._severe = severe - self._severe, severe
        for feature in sorted(appeared):
            logger.warning(
                "Dérive forte de %s pour le modèle %s (PSI=%.3f)",
                feature,
                version,
                psi[feature],
                extra={"event_type": "ml.drift", "feature": feature, "psi": psi[feature]},
            )

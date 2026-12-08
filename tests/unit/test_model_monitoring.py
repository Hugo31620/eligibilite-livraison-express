"""Suivi du modèle (ADR-0014) : observateur des prédictions et évaluation a posteriori."""

from dataclasses import replace

import pytest
from prometheus_client import REGISTRY

from eligibilite_livraison.abstractions.prediction_observer import PredictionObserver
from eligibilite_livraison.data.quality import clean_orders_data
from eligibilite_livraison.data.synthetic import SyntheticDatasetSource
from eligibilite_livraison.domain.model_artifact import ModelArtifact
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.infrastructure.dev.file_model_repository import FileModelRepository
from eligibilite_livraison.ml.evaluation import (
    MAX_ROC_AUC_DROP,
    MIN_EVALUATION_ORDERS,
    EvaluationReport,
    evaluate_on_recent_orders,
)
from eligibilite_livraison.observability.prediction_monitor import PrometheusPredictionObserver
from eligibilite_livraison.services.predictor import EligibilityPredictor, PredictorProvider
from tests.conftest import MODEL_VERSION


@pytest.fixture
def artifact(artifacts_dir):
    return FileModelRepository(artifacts_dir).load(MODEL_VERSION)


class RecordingObserver(PredictionObserver):
    def __init__(self):
        self.loaded, self.calls = [], []

    def model_loaded(self, metadata):
        self.loaded.append(metadata.model_version)

    def predictions_made(self, metadata, orders, predictions, inference_seconds):
        self.calls.append((len(orders), [p.decision for p in predictions], inference_seconds))


class BrokenObserver(PredictionObserver):
    def predictions_made(self, *args):
        raise RuntimeError("Prometheus en panne")


def test_trained_model_carries_its_reference_profile(artifact):
    assert artifact.metadata.reference_profile is not None
    assert artifact.metadata.reference_profile["rows"] == artifact.metadata.training_rows


def test_observer_sees_every_prediction(artifacts_dir, valid_order):
    observer = RecordingObserver()
    provider = PredictorProvider(FileModelRepository(artifacts_dir), MODEL_VERSION, 0.5, observer)

    provider.get().predict_many([OrderFeatures(**valid_order)] * 3)

    assert observer.loaded == [MODEL_VERSION]
    [(count, decisions, seconds)] = observer.calls
    assert count == 3
    assert len(decisions) == 3
    assert seconds >= 0


def test_monitoring_failure_never_breaks_a_prediction(artifact, valid_order):
    predictor = EligibilityPredictor(artifact, 0.5, BrokenObserver())
    assert predictor.predict(OrderFeatures(**valid_order)).decision in {"oui", "non"}


def test_models_without_reference_profile_still_serve(artifact, valid_order):
    legacy = ModelArtifact(
        artifact.pipeline,
        replace(artifact.metadata, model_version="0.9.0", reference_profile=None),
    )
    observer = PrometheusPredictionObserver(drift_window_size=10, drift_min_rows=1)
    observer.model_loaded(legacy.metadata)
    EligibilityPredictor(legacy, 0.5, observer).predict(OrderFeatures(**valid_order))
    served = sum(
        REGISTRY.get_sample_value(
            "express_predictions_total", {"model_version": "0.9.0", "decision": decision}
        )
        or 0
        for decision in ("oui", "non")
    )
    assert served == 1
    window = REGISTRY.get_sample_value("express_drift_window_orders", {"model_version": "0.9.0"})
    assert window is None


def test_severe_drift_is_logged_once(artifact, valid_order, caplog):
    observer = PrometheusPredictionObserver(drift_window_size=50, drift_min_rows=20)
    predictor = EligibilityPredictor(artifact, 0.5, observer)
    with caplog.at_level("WARNING"):
        predictor.predict_many([OrderFeatures(**valid_order)] * 30)
        predictor.predict_many([OrderFeatures(**valid_order)] * 30)
    drifts = [r for r in caplog.records if getattr(r, "event_type", None) == "ml.drift"]
    assert drifts, "une dérive forte doit être signalée"
    assert len({r.feature for r in drifts}) == len(drifts)  # une seule ligne par variable


# ─────────────────────────── évaluation a posteriori ───────────────────────────
@pytest.fixture(scope="module")
def labelled_orders():
    return clean_orders_data(SyntheticDatasetSource(n_rows=1200, random_state=7).load())


def test_evaluation_needs_enough_recent_orders(artifact, labelled_orders):
    assert evaluate_on_recent_orders(artifact, labelled_orders, MIN_EVALUATION_ORDERS - 1) is None


def test_evaluation_on_similar_orders_is_not_degraded(artifact, labelled_orders):
    report = evaluate_on_recent_orders(artifact, labelled_orders, 400)
    assert report.evaluated_orders == 400
    assert report.model_version == MODEL_VERSION
    assert set(report.metrics) == set(artifact.metadata.metrics)
    assert not report.degraded


def test_evaluation_flags_a_degraded_model():
    report = EvaluationReport(
        "1.0.0", 200, {"roc_auc": 0.80}, {"roc_auc": 0.80 + MAX_ROC_AUC_DROP + 0.01}
    )
    assert report.degraded
    assert report.roc_auc_drop == pytest.approx(MAX_ROC_AUC_DROP + 0.01)


def test_evaluation_skips_a_single_class_sample(artifact, labelled_orders):
    one_class = labelled_orders[labelled_orders["express_eligible"] == 1]
    assert evaluate_on_recent_orders(artifact, one_class, 100) is None

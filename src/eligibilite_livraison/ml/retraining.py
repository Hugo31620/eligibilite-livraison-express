"""Cas d'usage « réentraîner si nécessaire », appelé par l'orchestrateur (ADR-0009).

L'entraînement est une **exécution**, pas une étape de construction (séance 4) : il ne passe
pas par la CI/CD, il tourne quand il y a suffisamment de nouvelles données.

Le nouveau modèle est publié sous une nouvelle version, mais **n'est pas mis en service** :
l'API continue de servir ``MODEL_VERSION``. Passer en production reste une décision humaine
(validation des métriques, puis bascule Blue/Green, ADR-0005).
"""

import logging
from dataclasses import dataclass

import pandas as pd

from eligibilite_livraison.abstractions.dataset_source import DatasetSource
from eligibilite_livraison.abstractions.model_repository import ModelRepository
from eligibilite_livraison.data.quality import clean_orders_data
from eligibilite_livraison.domain.model_artifact import ModelMetadata, next_minor_version
from eligibilite_livraison.ml.evaluation import EvaluationReport, evaluate_on_recent_orders
from eligibilite_livraison.ml.training import TrainingService

logger = logging.getLogger(__name__)

FIRST_MODEL_VERSION = "1.0.0"


@dataclass(frozen=True)
class RetrainingOutcome:
    trained: bool
    reason: str
    usable_orders: int
    previous_version: str | None
    new_model: ModelMetadata | None = None
    # Performance réelle du modèle précédent sur les commandes récentes (ADR-0014).
    evaluation: EvaluationReport | None = None


class _Snapshot(DatasetSource):
    """Les données déjà lues : décision et entraînement portent exactement sur le même jeu."""

    def __init__(self, data: pd.DataFrame) -> None:
        self._data = data

    def load(self) -> pd.DataFrame:
        return self._data


class RetrainingService:
    def __init__(
        self,
        dataset_source: DatasetSource,
        repository: ModelRepository,
        *,
        min_new_orders: int,
    ) -> None:
        if min_new_orders < 1:
            raise ValueError("min_new_orders doit être strictement positif.")
        self._dataset_source = dataset_source
        self._repository = repository
        self._min_new_orders = min_new_orders

    def run(self) -> RetrainingOutcome:
        data = self._dataset_source.load()
        cleaned = clean_orders_data(data)
        usable = len(cleaned)
        versions = self._repository.list_versions()

        if not versions:
            return self._train(data, FIRST_MODEL_VERSION, usable, None, "aucun modèle publié")

        latest = versions[-1]
        previous_artifact = self._repository.load(latest)
        previous = previous_artifact.metadata
        trained_on = previous.training_rows + previous.test_rows
        new_orders = usable - trained_on
        evaluation = evaluate_on_recent_orders(previous_artifact, cleaned, new_orders)
        _log_evaluation(evaluation)
        if new_orders < self._min_new_orders:
            reason = (
                f"{new_orders} nouvelle(s) commande(s) depuis le modèle {latest} "
                f"(seuil : {self._min_new_orders})"
            )
            logger.info("Pas de réentraînement : %s", reason)
            return RetrainingOutcome(False, reason, usable, latest, evaluation=evaluation)

        reason = f"{new_orders} nouvelles commandes depuis le modèle {latest}"
        outcome = self._train(data, next_minor_version(latest), usable, latest, reason)
        return RetrainingOutcome(
            outcome.trained,
            outcome.reason,
            outcome.usable_orders,
            outcome.previous_version,
            outcome.new_model,
            evaluation,
        )

    def _train(
        self,
        data: pd.DataFrame,
        version: str,
        usable: int,
        previous_version: str | None,
        reason: str,
    ) -> RetrainingOutcome:
        logger.info("Réentraînement vers %s : %s", version, reason)
        metadata = TrainingService(_Snapshot(data), self._repository).run(version)
        logger.info(
            "Modèle %s publié (non servi). Pour le mettre en service après validation : "
            "MODEL_VERSION=%s",
            version,
            version,
        )
        return RetrainingOutcome(True, reason, usable, previous_version, metadata)


def _log_evaluation(report: EvaluationReport | None) -> None:
    """Événement structuré ``ml.model_evaluation`` : suivi dans Kibana (ADR-0013, ADR-0014)."""
    if report is None:
        return
    logger.log(
        logging.WARNING if report.degraded else logging.INFO,
        "Modèle %s sur %d commandes récentes : ROC AUC %.3f (entraînement %.3f)%s",
        report.model_version,
        report.evaluated_orders,
        report.metrics["roc_auc"],
        report.training_metrics["roc_auc"],
        " — DÉGRADÉ, réentraînement à valider" if report.degraded else "",
        extra={
            "event_type": "ml.model_evaluation",
            "model_version": report.model_version,
            "evaluated_orders": report.evaluated_orders,
            "metrics": report.metrics,
            "training_metrics": report.training_metrics,
            "roc_auc_drop": report.roc_auc_drop,
            "degraded": report.degraded,
        },
    )

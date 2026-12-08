"""Performance réelle du modèle sur les commandes récentes (ADR-0014).

On ne sait qu'**a posteriori** si une commande a pu partir dans la journée : l'ERP renseigne
alors ``express_eligible``. L'orchestrateur (ADR-0009) recalcule donc, à chaque passage, les
métriques du dernier modèle sur les commandes **arrivées après son entraînement**, et les
compare à celles mesurées à l'entraînement.

Hypothèse : la source renvoie les commandes dans leur ordre d'arrivée (ordre d'insertion
MongoDB, identifiants ERP croissants) ; les plus récentes sont donc en fin de jeu.
"""

from dataclasses import dataclass

import pandas as pd

from eligibilite_livraison.domain.features import FEATURE_COLUMNS, TARGET_COLUMN
from eligibilite_livraison.domain.model_artifact import ModelArtifact
from eligibilite_livraison.ml.metrics import compute_metrics

# Seuil d'alerte (ADR-0014) : 5 points de ROC AUC perdus = le modèle n'est plus fiable.
MAX_ROC_AUC_DROP = 0.05
MIN_EVALUATION_ORDERS = 50


@dataclass(frozen=True)
class EvaluationReport:
    model_version: str
    evaluated_orders: int
    metrics: dict[str, float]
    training_metrics: dict[str, float]

    @property
    def roc_auc_drop(self) -> float:
        return round(self.training_metrics["roc_auc"] - self.metrics["roc_auc"], 6)

    @property
    def degraded(self) -> bool:
        return self.roc_auc_drop > MAX_ROC_AUC_DROP


def evaluate_on_recent_orders(
    artifact: ModelArtifact, orders: pd.DataFrame, recent_count: int
) -> EvaluationReport | None:
    """Évalue ``artifact`` sur les ``recent_count`` dernières commandes nettoyées.

    ``None`` s'il y en a trop peu, ou une seule classe (ROC AUC indéfinie).
    """
    if recent_count < MIN_EVALUATION_ORDERS:
        return None
    recent = orders.tail(recent_count)
    labels = recent[TARGET_COLUMN]
    if labels.nunique() < 2:
        return None
    features = recent[list(FEATURE_COLUMNS)]
    pipeline = artifact.pipeline
    metrics = compute_metrics(
        labels, pipeline.predict(features), pipeline.predict_proba(features)[:, 1]
    )
    return EvaluationReport(
        model_version=artifact.metadata.model_version,
        evaluated_orders=len(recent),
        metrics=metrics,
        training_metrics=dict(artifact.metadata.metrics),
    )

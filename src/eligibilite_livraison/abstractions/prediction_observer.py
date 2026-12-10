"""Port du suivi du modèle en production (ADR-0014).

Le prédicteur signale ce qu'il a fait ; il ne sait pas où partent ces informations
(Prometheus aujourd'hui). Inversion de dépendance : le service ne dépend que de ce contrat.
"""

from abc import ABC
from collections.abc import Sequence

from eligibilite_livraison.domain.model_artifact import ModelMetadata
from eligibilite_livraison.domain.order import OrderFeatures
from eligibilite_livraison.domain.prediction import Prediction


class PredictionObserver(ABC):  # noqa: B024 - toutes les méthodes sont facultatives
    """Observateur des prédictions. Ne doit jamais faire échouer une prédiction."""

    def model_loaded(self, metadata: ModelMetadata) -> None:  # noqa: B027
        """Le modèle ``metadata`` vient d'être chargé et sert désormais les prédictions."""

    def predictions_made(  # noqa: B027
        self,
        metadata: ModelMetadata,
        orders: Sequence[OrderFeatures],
        predictions: Sequence[Prediction],
        inference_seconds: float,
    ) -> None:
        """``predictions`` vient d'être rendu pour ``orders`` (même ordre)."""


class NoPredictionObserver(PredictionObserver):
    """Aucun suivi (outils, tests unitaires)."""

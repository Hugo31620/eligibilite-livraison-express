"""Dérive des données en production (ADR-0014).

Sans vérité terrain immédiate (on ne sait qu'a posteriori si la commande est partie dans la
journée), on surveille ce qui **entre** dans le modèle : si les commandes reçues ne
ressemblent plus à celles de l'entraînement, ses performances ne sont plus garanties.

Indicateur : le **PSI** (*Population Stability Index*) par variable, comparé à un profil de
référence calculé sur le jeu d'entraînement et enregistré avec le modèle (metadata.json).

    PSI = Σ (p_prod - p_ref) × ln(p_prod / p_ref)     sur les classes de la variable

Lecture usuelle : < 0,1 stable ; 0,1 à 0,2 dérive modérée ; > 0,2 dérive forte.
"""

import math
import threading
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import pandas as pd

from eligibilite_livraison.domain.features import CATEGORICAL_FEATURES, NUMERIC_FEATURES

PSI_MODERATE = 0.1
PSI_SEVERE = 0.2
_EPSILON = 1e-4  # évite ln(0) quand une classe est vide d'un côté
_DEFAULT_BINS = 10

ReferenceProfile = dict[str, Any]


def build_reference_profile(frame: pd.DataFrame, n_bins: int = _DEFAULT_BINS) -> ReferenceProfile:
    """Distribution de chaque variable sur le jeu d'entraînement, sérialisable en JSON.

    - numérique : bornes des déciles (dédupliquées : ``weekend`` n'a que 2 classes) ;
    - catégorielle : fréquence de chaque modalité.
    """
    numeric: dict[str, dict[str, list[float]]] = {}
    for feature in NUMERIC_FEATURES:
        values = frame[feature].astype(float).to_numpy()
        quantiles = np.quantile(values, np.linspace(0, 1, n_bins + 1)[1:-1])
        edges = sorted({float(edge) for edge in quantiles})
        numeric[feature] = {"edges": edges, "proportions": _numeric_proportions(values, edges)}

    categorical: dict[str, dict[str, float]] = {}
    for feature in CATEGORICAL_FEATURES:
        frequencies = frame[feature].astype(str).value_counts(normalize=True)
        categorical[feature] = {str(key): float(value) for key, value in frequencies.items()}

    return {"rows": len(frame), "numeric": numeric, "categorical": categorical}


def population_stability_index(expected: Sequence[float], actual: Sequence[float]) -> float:
    if len(expected) != len(actual):
        raise ValueError("Les deux distributions doivent avoir le même nombre de classes.")
    psi = 0.0
    for reference, observed in zip(expected, actual, strict=True):
        reference, observed = max(reference, _EPSILON), max(observed, _EPSILON)
        psi += (observed - reference) * math.log(observed / reference)
    return round(psi, 6)


def feature_psi(profile: ReferenceProfile, rows: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """PSI de chaque variable des ``rows`` (valeurs brutes des commandes) vs la référence."""
    result: dict[str, float] = {}
    for feature, reference in profile["numeric"].items():
        values = np.array([float(row[feature]) for row in rows])
        observed = _numeric_proportions(values, reference["edges"])
        result[feature] = population_stability_index(reference["proportions"], observed)
    for feature, reference in profile["categorical"].items():
        categories = list(reference)
        counts = dict.fromkeys(categories, 0)
        unknown = 0
        for row in rows:
            value = str(row[feature])
            if value in counts:
                counts[value] += 1
            else:
                unknown += 1
        total = len(rows)
        expected = [reference[category] for category in categories] + [0.0]
        observed = [counts[category] / total for category in categories] + [unknown / total]
        result[feature] = population_stability_index(expected, observed)
    return result


def _numeric_proportions(values: np.ndarray, edges: Sequence[float]) -> list[float]:
    bins = np.concatenate(([-np.inf], np.asarray(edges, dtype=float), [np.inf]))
    counts, _ = np.histogram(values, bins=bins)
    return [float(count) / len(values) for count in counts]


class DriftMonitor:
    """Fenêtre glissante des dernières commandes prédites et PSI par variable.

    Thread-safe : les prédictions synchrones de FastAPI tournent dans un pool de threads.
    """

    def __init__(self, profile: ReferenceProfile, window_size: int, min_rows: int = 100) -> None:
        if window_size < 1:
            raise ValueError("window_size doit être strictement positif.")
        self._profile = profile
        self._window: deque[Mapping[str, Any]] = deque(maxlen=window_size)
        self._min_rows = min(min_rows, window_size)
        self._lock = threading.Lock()

    def add(self, rows: Iterable[Mapping[str, Any]]) -> None:
        with self._lock:
            self._window.extend(rows)

    @property
    def size(self) -> int:
        return len(self._window)

    def psi(self) -> dict[str, float] | None:
        """``None`` tant que la fenêtre est trop petite pour être significative."""
        with self._lock:
            rows = list(self._window)
        if len(rows) < self._min_rows:
            return None
        return feature_psi(self._profile, rows)

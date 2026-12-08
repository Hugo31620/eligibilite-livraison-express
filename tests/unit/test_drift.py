import pytest

from eligibilite_livraison.data.quality import clean_orders_data
from eligibilite_livraison.data.synthetic import SyntheticDatasetSource
from eligibilite_livraison.domain.features import FEATURE_COLUMNS
from eligibilite_livraison.ml.drift import (
    PSI_MODERATE,
    PSI_SEVERE,
    DriftMonitor,
    build_reference_profile,
    feature_psi,
    population_stability_index,
)


@pytest.fixture(scope="module")
def orders():
    return clean_orders_data(SyntheticDatasetSource(n_rows=3000).load())


@pytest.fixture(scope="module")
def profile(orders):
    return build_reference_profile(orders.iloc[:2000])


def _rows(frame):
    return frame[list(FEATURE_COLUMNS)].to_dict(orient="records")


def test_identical_distributions_have_a_zero_psi():
    assert population_stability_index([0.2, 0.3, 0.5], [0.2, 0.3, 0.5]) == 0


def test_psi_grows_with_the_shift():
    reference = [0.25, 0.25, 0.25, 0.25]
    small = population_stability_index(reference, [0.28, 0.25, 0.24, 0.23])
    large = population_stability_index(reference, [0.70, 0.10, 0.10, 0.10])
    assert 0 < small < PSI_MODERATE < PSI_SEVERE < large


def test_psi_rejects_distributions_of_different_sizes():
    with pytest.raises(ValueError, match="même nombre"):
        population_stability_index([0.5, 0.5], [1.0])


def test_reference_profile_covers_every_feature_and_is_json_ready(profile):
    import json

    assert set(profile["numeric"]) | set(profile["categorical"]) == set(FEATURE_COLUMNS)
    for reference in profile["numeric"].values():
        assert sum(reference["proportions"]) == pytest.approx(1.0)
        assert len(reference["proportions"]) == len(reference["edges"]) + 1
    for frequencies in profile["categorical"].values():
        assert sum(frequencies.values()) == pytest.approx(1.0)
    json.dumps(profile)  # enregistré dans metadata.json


def test_same_population_shows_no_drift(profile, orders):
    psi = feature_psi(profile, _rows(orders.iloc[2000:]))
    assert max(psi.values()) < PSI_MODERATE


def test_shifted_population_shows_a_severe_drift(profile, orders):
    shifted = orders.iloc[2000:].copy()
    shifted["distance_km"] = shifted["distance_km"] * 3  # livraisons beaucoup plus lointaines
    shifted["weather"] = "neige"
    psi = feature_psi(profile, _rows(shifted))
    assert psi["distance_km"] > PSI_SEVERE
    assert psi["weather"] > PSI_SEVERE
    assert psi["hour"] < PSI_MODERATE


def test_unknown_category_counts_as_drift(profile, orders):
    rows = _rows(orders.iloc[2000:2300])
    for row in rows:
        row["delivery_zone"] = "zone_inconnue"
    assert feature_psi(profile, rows)["delivery_zone"] > PSI_SEVERE


def test_monitor_waits_for_a_significant_window(profile, orders):
    monitor = DriftMonitor(profile, window_size=200, min_rows=100)
    monitor.add(_rows(orders.iloc[2000:2050]))
    assert monitor.psi() is None
    monitor.add(_rows(orders.iloc[2050:2400]))
    assert monitor.size == 200  # fenêtre glissante : les plus anciennes sont oubliées
    assert set(monitor.psi()) == set(FEATURE_COLUMNS)


def test_monitor_rejects_an_empty_window(profile):
    with pytest.raises(ValueError, match="window_size"):
        DriftMonitor(profile, window_size=0)

"""Validation of equation replay, NOT measured field-trial reproduction."""
from copy import deepcopy
import math

import numpy as np
import pytest

pytest.importorskip("flask")
from app.studio_vordonis2025 import (
    _array_positions, _column_row_scan, _power, _transfer,
    _uniform_closed_form_power, run_aoa_paper,
)
from app.validators import ValidationError


def _node(kind, name, d, angle, params):
    return {"id": name, "type": kind, "name": name,
            "x": d * math.cos(math.radians(angle)),
            "y": d * math.sin(math.radians(angle)),
            "z": 1.3, "params": params}


@pytest.fixture
def project():
    return {
        "nodes": [
            _node("ap", "AP1", 8.5, -15.0, {"freqGHz": 3.55}),
            _node("ris", "RIS1", 0.0, 0.0,
                  {"freqGHz": 3.55, "arraySize": 32, "bits": 1, "normalAngle": 0}),
            _node("ue", "UE1", 8.5, 30.0, {}),
        ],
        "edges": [{"source": "AP1", "target": "RIS1"}, {"source": "RIS1", "target": "UE1"}],
        "settings": {"environment": "outdoor", "seed": 42},
        "selection": {"ap": "AP1", "ris": "RIS1", "ue": "UE1"},
    }


def test_paper_reference_replay_separates_reported_and_modeled(project):
    original = deepcopy(project)
    out = run_aoa_paper(project)
    r = out["result"]
    assert out["action"] == "vordonis2025"
    assert out["source"]["identifier"] == "arXiv:2502.10671v1"
    assert r["paper_nominal_geometry"] is True
    assert r["tx_azimuth_deg"] == pytest.approx(-15)
    assert r["focus_azimuth_deg"] == pytest.approx(30)
    assert r["tx_ris_distance_m"] == pytest.approx(8.5)
    assert r["ris_rx_distance_m"] == pytest.approx(8.5)
    assert r["physical_elements"] == 1024
    assert r["paper_dual_polarization_control_count"] == 2048
    assert r["paper_vna_frequency_samples"] == 801
    assert r["outdoor_codebook_size"] == 13
    assert r["indoor_test_positions"] == 4

    # Published aggregate observations from Sec. V-C are not overwritten
    # by fitted/desired outputs: report actual modeled discrepancies.
    assert r["outdoor_reported_max_error_deg"] == 0
    assert r["outdoor_reported_min_margin_dB"] == 5
    assert r["outdoor_model_max_error_deg"] == 0
    assert r["outdoor_model_min_margin_dB"] == pytest.approx(0.19585686992113627, abs=1e-8)
    assert r["outdoor_reported_margin_met"] is False
    assert r["indoor_reported_max_error_deg"] == 10
    assert r["indoor_model_max_error_deg"] == 0
    assert r["indoor_adaptive_max_reported_error_deg"] == 0
    assert r["indoor_adaptive_min_reported_mismatch_count"] == 1
    assert r["indoor_adaptive_min_model_unresolved_count"] == 4
    assert len(out["rows"]) == 25
    assert all(row["estimated_angle_deg"] is None and row["ambiguous"]
               for row in out["rows"] if row["scenario"] == "indoor adaptive min modeled")
    assert len(out["trace"]) == 121
    assert all(-60 <= row["y"] <= 0 for row in out["trace"])
    states = np.asarray(out["phases"]["phase_grid"]["phase_states"])
    phase_deg = np.asarray(out["phases"]["phase_grid"]["quantized_deg"])
    assert states.shape == (32, 32)
    assert set(states.ravel()) <= {0, 1}
    assert set(phase_deg.ravel()) <= {90, 270}
    assert any("No raw VNA powers" in msg for msg in out["warnings"])
    assert run_aoa_paper(project) == out
    assert project == original


def test_equation_checks_and_production_array_factor(project):
    r = run_aoa_paper(project)["result"]
    assert r["max_continuous_peak_error"] < 1e-12
    assert r["max_uniform_closed_form_difference"] < 1e-12
    assert r["max_core_array_factor_difference_dB"] < 1e-8
    assert r["focus_continuous_normalized_power"] == pytest.approx(1)
    assert r["focus_greedy_final_normalized_power"] > r["focus_greedy_initial_normalized_power"]
    assert r["focus_greedy_final_normalized_power"] <= 1
    assert r["adaptive_max_monotone"] and r["adaptive_min_monotone"]


@pytest.mark.parametrize("n,pitch", [(4, 0.5), (7, 0.35), (16, 0.7)])
def test_uniform_farfield_agrees_with_closed_form_dirichlet_kernel(n, pitch):
    frequency = 3.55e9
    p = _array_positions(n, pitch * 3e8 / frequency)
    for angle in (-80, -15, 0, 22.5, 70):
        transfer = _transfer(p, frequency, -15, angle)
        # Uniform array response is separable and independently calculable by
        # the geometric series. Continuous matched phase must attain N².
        power = _power(np.full(n * n, 1j), transfer)
        assert power == pytest.approx(_uniform_closed_form_power(n, pitch, -15, angle), abs=1e-12)
        assert _power(transfer.conj(), transfer) == pytest.approx(1.0, abs=1e-12)


def test_the_paper_column_row_flipping_algorithm_is_independent_of_randomness():
    n = 12
    freq = 3.55e9
    p = _array_positions(n, 0.5 * 3e8 / freq)
    transfer = _transfer(p, freq, -15, 30)
    for objective in ("max", "min"):
        weights, history = _column_row_scan(transfer, n, passes=2, objective=objective)
        assert len(history) == 3
        assert set(weights) <= {1j, -1j}
        assert _power(weights, transfer) == pytest.approx(history[-1], abs=1e-12)
        assert all(b >= a - 1e-12 if objective == "max" else b <= a + 1e-12
                   for a, b in zip(history, history[1:]))


def test_indoor_and_edited_geometry_replayed_instead_of_fixed_results(project):
    # Source indoor geometry at the same angle; ideal normalized array
    # factor intentionally ignores the range, unlike measured propagation.
    project["nodes"][0] = _node("ap", "AP1", 5.5, -15, {"freqGHz": 3.55})
    project["settings"]["environment"] = "indoor"
    indoor = run_aoa_paper(project)
    assert indoor["result"]["paper_nominal_geometry"] is True
    assert indoor["result"]["tx_ris_distance_m"] == pytest.approx(5.5)
    assert indoor["result"]["paper_reported_tx_ris_distance_m"] == 5.5
    project["nodes"][0] = _node("ap", "AP1", 5.5, -10, {"freqGHz": 3.55})
    project["nodes"][1]["params"]["arraySize"] = 12
    variant = run_aoa_paper(project)
    assert variant["result"]["paper_nominal_geometry"] is False
    assert variant["result"]["tx_azimuth_deg"] == pytest.approx(-10)
    assert variant["result"]["physical_elements"] == 144
    assert variant["trace"] != indoor["trace"]
    assert variant["result"]["max_uniform_closed_form_difference"] < 1e-12
    assert any("Edited project" in msg for msg in variant["warnings"])


@pytest.mark.parametrize("change,match", [
    ("bits", "bits"), ("frequency", "frequencies"),
    ("z", "equal-height"), ("wall", "does not model walls"),
    ("coincident", "coincide"), ("backside", "same-side"),
])
def test_rejects_unsupported_paper_case(project, change, match):
    if change == "bits":
        project["nodes"][1]["params"]["bits"] = 2
    elif change == "frequency":
        project["nodes"][0]["params"]["freqGHz"] = 5.8
    elif change == "z":
        project["nodes"][2]["z"] = 2
    elif change == "wall":
        project["nodes"].append({"type": "wall", "id": "W1", "name": "W1"})
    elif change == "coincident":
        project["nodes"][0].update(x=0, y=0)
    elif change == "backside":
        project["nodes"][2].update(x=-8.5, y=0)
    with pytest.raises(ValidationError, match=match):
        run_aoa_paper(project)

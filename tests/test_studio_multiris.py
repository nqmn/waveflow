"""Numerical and reproducibility checks for independent/cooperative RIS experiments."""
from copy import deepcopy
from itertools import product
import cmath
import math
import random

import pytest

pytest.importorskip("flask")
from app.studio import run_project
from app.studio_multiris import _best_joint_phases, run_multiris
from app.validators import ValidationError


@pytest.fixture
def project():
    return {
        "nodes": [
            {"id": "ap", "type": "ap", "name": "AP1", "x": 0, "y": 0, "z": 0,
             "params": {"freqGHz": 5.8, "powerDbm": 20, "antennaGainDb": 3,
                        "bandwidthMHz": 20}},
            {"id": "r1", "type": "ris", "name": "RIS1", "x": 5, "y": 3, "z": 0,
             "params": {"freqGHz": 5.8, "arraySize": 8, "bits": 2, "reflectionMagnitude": 1}},
            {"id": "r2", "type": "ris", "name": "RIS2", "x": 5, "y": -3, "z": 0,
             "params": {"freqGHz": 5.8, "arraySize": 8, "bits": 2, "reflectionMagnitude": 1}},
            {"id": "ue", "type": "ue", "name": "UE1", "x": 10, "y": 0, "z": 0,
             "params": {"antennaGainDb": 3, "noiseFigureDb": 5}},
        ],
        "edges": [
            {"source": "ap", "target": "r1"}, {"source": "r1", "target": "ue"},
            {"source": "ap", "target": "r2"}, {"source": "r2", "target": "ue"},
        ],
        "settings": {"engine": "lightris", "seed": 42},
        "selection": {"ap": "ap", "ris": "r1", "ue": "ue"},
    }


def _must_not_call_native(data):
    pytest.fail("The ideal cooperative model must not call LightRIS/SimRIS")


def test_multi_selection_brings_native_links_and_ranks(project):
    project["nodes"][2].update(x=6, y=-1, z=0)
    original = deepcopy(project)
    run = run_multiris("multi-select", project, run_project)
    result, rows = run["result"], run["rows"]
    assert len(rows) == result["candidate_count"] == 2
    assert result["best_ris"] == rows[0]["ris"]
    assert rows[0]["rank"] == 1 and rows[1]["rank"] == 2
    assert rows[0]["snr_dB"] >= rows[1]["snr_dB"]
    assert result["best_snr_dB"] == pytest.approx(rows[0]["snr_dB"])
    for row in rows:
        separate = deepcopy(project)
        separate["action"] = "connect"
        separate["selection"]["ris"] = row["ris"]
        native = run_project(separate)["result"]
        assert row["snr_dB"] == pytest.approx(native["snr_dB"])
        assert row["pwr_dBm"] == pytest.approx(native["pwr_dBm"])
        assert row["beam_angle_deg"] == pytest.approx(native["beam_angle"])
        assert row["engine"] == native["channel_model_used"]
    assert run_multiris("multi-select", project, run_project) == run
    assert project == original


def test_cooperative_symmetric_analytical_reference(project):
    original = deepcopy(project)
    run = run_multiris("cooperative", project, _must_not_call_native)
    r = run["result"]
    assert r["candidate_count"] == 2
    # Distances, two-hop Friis power and noise floor computed independently
    # in dB (production computes complex linear-field amplitudes).
    wavelength = 299792458.0 / 5.8e9
    distance = math.sqrt(34)
    fspl_one_hop_db = 20 * math.log10(4 * math.pi * distance / wavelength)
    expected_single_dbm = 20 + 3 + 3 + 20 * math.log10(64) - 2 * fspl_one_hop_db
    expected_noise = -174 + 10 * math.log10(20e6) + 5
    assert all(row["distance_tx_m"] == pytest.approx(distance) for row in run["rows"])
    assert all(row["distance_rx_m"] == pytest.approx(distance) for row in run["rows"])
    assert all(row["single_pwr_dBm"] == pytest.approx(expected_single_dbm) for row in run["rows"])
    assert r["best_single_pwr_dBm"] == pytest.approx(expected_single_dbm)
    assert r["noise_power_dBm"] == pytest.approx(expected_noise)
    assert r["optimized_pwr_dBm"] == pytest.approx(expected_single_dbm + 6.020599913279624)
    assert r["optimized_snr_dB"] == pytest.approx(r["optimized_pwr_dBm"] - expected_noise)
    assert r["optimized_gain_over_best_dB"] == pytest.approx(6.020599913279624)
    assert r["continuous_gain_over_best_dB"] == pytest.approx(6.020599913279624)
    assert r["zero_phase_gain_over_best_dB"] == pytest.approx(6.020599913279624)
    assert r["incoherent_gain_over_best_dB"] == pytest.approx(3.010299956639812)
    assert r["opposed_pair_residual_ratio"] < 1e-28
    assert r["opposed_pair_expected_residual_ratio"] == 0
    assert "not LightRIS/SimRIS" in r["model"]
    assert not any("not satisfied" in warning for warning in run["warnings"])
    assert run_multiris("cooperative", project, _must_not_call_native) == run
    assert project == original


def test_cooperative_unequal_paths_matches_brute_force_and_analytic_bound(project):
    project["nodes"][2].update(x=5, y=-4.13, z=1.0)
    project["nodes"][2]["params"].update(bits=3, reflectionMagnitude=0.65)
    run = run_multiris("cooperative", project, _must_not_call_native)
    rows, r = run["rows"], run["result"]
    # Build two field coefficients independently from physical geometry and
    # two-hop Friis power, not from the optimizer's intermediate variables.
    wavelength = 299792458.0 / 5.8e9
    g_product = 10 ** (6 / 10)
    channels = []
    for node in project["nodes"][1:3]:
        d1 = math.sqrt(node["x"] ** 2 + node["y"] ** 2 + node["z"] ** 2)
        d2 = math.sqrt((node["x"] - 10) ** 2 + node["y"] ** 2 + node["z"] ** 2)
        path_power = g_product * (wavelength / (4 * math.pi * d1)) ** 2 * (wavelength / (4 * math.pi * d2)) ** 2
        magnitude = math.sqrt(path_power) * node["params"]["arraySize"] ** 2 * node["params"]["reflectionMagnitude"]
        channels.append(cmath.rect(magnitude, -2 * math.pi * (d1 + d2) / wavelength))
    brute = max(
        abs(channels[0] * cmath.exp(1j * 2 * math.pi * p / 4)
            + channels[1] * cmath.exp(1j * 2 * math.pi * q / 8)) ** 2
        for p, q in product(range(4), range(8))
    )
    assert r["optimized_normalized_power"] == pytest.approx(brute, rel=1e-12, abs=0)
    assert r["continuous_normalized_power"] == pytest.approx((sum(abs(c) for c in channels)) ** 2, rel=1e-12, abs=0)
    residual = (abs(channels[0]) - abs(channels[1])) ** 2 / (sum(abs(c) for c in channels) ** 2)
    assert r["opposed_pair_residual_ratio"] == pytest.approx(residual, rel=1e-12)
    assert r["optimized_gain_over_best_dB"] <= r["continuous_gain_over_best_dB"] + 1e-11
    assert r["optimized_gain_over_best_dB"] >= r["zero_phase_gain_over_best_dB"] - 1e-11
    for row in rows:
        assert row["optimized_phase_deg"] % (360 / (2 ** row["bits"])) == pytest.approx(0)


@pytest.mark.parametrize("bits", [[1, 2, 1], [2, 3, 4], [3, 1, 2, 2]])
def test_joint_optimizer_matches_exhaustive_search(bits):
    rng = random.Random(147)
    for _ in range(4):
        coeff = [cmath.rect(rng.uniform(0.01, 1), rng.uniform(-math.pi, math.pi)) for b in bits]
        _, selected = _best_joint_phases(coeff, bits)
        exhaustive = max(
            abs(sum(z * cmath.exp(2j * math.pi * k / (2 ** b))
                    for z, b, k in zip(coeff, bits, indices))) ** 2
            for indices in product(*(range(2 ** b) for b in bits))
        )
        assert abs(selected) ** 2 == pytest.approx(exhaustive, rel=1e-12, abs=0)


@pytest.mark.parametrize("change,match", [
    ("one", "2 to 8"),
    ("serial", "parallel"),
    ("wall", "does not model walls"),
    ("freq", "frequency"),
    ("coincident", "one wavelength"),
    ("zero", "nonzero reflection"),
    ("rho", "reflectionMagnitude"),
])
def test_cooperative_rejects_invalid_or_unsupported_models(project, change, match):
    if change == "one":
        project["nodes"].pop(2)
        project["edges"] = project["edges"][:2]
    elif change == "serial":
        project["edges"].append({"source": "r1", "target": "r2"})
    elif change == "wall":
        project["nodes"].append({"id": "w", "name": "W", "type": "wall"})
    elif change == "freq":
        project["nodes"][2]["params"]["freqGHz"] = 28
    elif change == "coincident":
        project["nodes"][2].update(x=0, y=0, z=0)
    elif change == "zero":
        for node in project["nodes"][1:3]:
            node["params"]["reflectionMagnitude"] = 0
    elif change == "rho":
        project["nodes"][2]["params"]["reflectionMagnitude"] = 1.5
    with pytest.raises(ValidationError, match=match):
        run_multiris("cooperative", project, _must_not_call_native)

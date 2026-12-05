"""Regression checks against Liu et al.'s published numerical examples."""

import json
import math

import numpy as np
import pytest

from app.studio_liu2024 import run_quantization_paper
from app.validators import ValidationError


@pytest.fixture(scope="module")
def replay():
    return run_quantization_paper({})


def test_fig2_reproduces_printed_angles(replay):
    result = replay["result"]
    assert replay["action"] == "liu2024"
    assert result["element_count"] == 256
    assert result["frequency_ghz"] == 30
    assert result["spacing_wavelengths"] == 0.5
    assert result["tx_angle_deg"] == 30
    assert result["target_angle_deg"] == 120
    # Independent Corollary 3 expression, given the published angles.
    expected = math.degrees(math.acos(2 - 2 * math.cos(math.pi / 6) - math.cos(2 * math.pi / 3)))
    assert result["analytic_quant_angle_deg"] == pytest.approx(expected, abs=1e-12)
    assert result["analytic_quant_angle_deg"] == pytest.approx(39.829, abs=0.002)
    assert result["numerical_quant_angle_deg"] == pytest.approx(39.833, abs=0.002)
    assert result["main_beam_angle_deg"] == pytest.approx(120, abs=0.01)


def test_fig3_single_specular_beam_and_fig4_sweep(replay):
    result = replay["result"]
    assert result["specular_strong_peak_count"] == 1
    assert result["specular_beam_angle_deg"] == pytest.approx(150, abs=0.001)
    assert [entry["target_angle_deg"] for entry in replay["angle_sweep"]] == [90, 105, 120, 135, 150, 165]
    assert result["max_fig4_error_deg"] < 0.15
    for item in replay["angle_sweep"]:
        assert abs(item["analytic_quant_angle_deg"] - item["numerical_quant_angle_deg"]) < 0.15
        assert item["strong_peak_count"] == (1 if item["target_angle_deg"] == 150 else 2)


def test_fig2_phase_grid_is_actual_ula_not_fake_planar(replay):
    phases = replay["phases"]
    assert phases["array_shape"] == [1, 256]
    grid = np.array(phases["phase_grid"]["quantized_deg"])
    ideal = np.array(phases["phase_grid"]["ideal_deg"])
    assert grid.shape == ideal.shape == (1, 256)
    assert set(np.unique(grid)) == {0, 180}
    independent = np.where(np.cos(np.deg2rad(ideal)) >= 0, 0, 180)
    assert np.array_equal(independent, grid)


def test_mf_codebook_uses_fixed_map_for_all_five_targets(replay):
    assert replay["mf_target_angles_deg"] == [100, 110, 120, 130, 140]
    map_bits = np.asarray(replay["mf_map"])
    codes = np.asarray(replay["mf_codewords_deg"])
    assert codes.shape == (5, 256)
    assert map_bits.shape == (256,)
    assert set(np.unique(codes)) == {0, 90, 180, 270}
    assert set(np.unique(map_bits)) == {0, 1}
    assert np.all((codes / 90).astype(int) % 2 == map_bits)
    assert replay["result"]["mf_map_mismatch_count"] == 0
    assert replay["result"]["mf_phase_violation_count"] == 0
    assert replay["result"]["mf_average_gain_db_over_single_random_map"] == pytest.approx(1.06220309476, abs=1e-8)


def test_seed_only_changes_random_baseline(replay):
    changed = run_quantization_paper({"settings": {"liuSeed": 7}})
    assert changed["result"]["random_seed"] == 7
    assert changed["result"]["mf_average_gain_db_over_single_random_map"] != replay["result"]["mf_average_gain_db_over_single_random_map"]
    assert changed["mf_codewords_deg"] == replay["mf_codewords_deg"]
    assert changed["rows"] == replay["rows"]
    assert changed["angle_sweep"] == replay["angle_sweep"]


@pytest.mark.parametrize("seed", [True, -1, 2.5, float("inf"), "bad", 2**32])
def test_seed_validation(seed):
    with pytest.raises(ValidationError, match="liuSeed"):
        run_quantization_paper({"settings": {"liuSeed": seed}})


def test_response_rows_and_serialization(replay):
    assert replay["result"]["all_checks_pass"]
    assert replay["result"]["checks_passed"] == replay["result"]["checks_total"] == len(replay["rows"]) == 21
    assert all(r["pass"] for r in replay["rows"])
    assert replay["source"]["doi"] == "10.1109/LWC.2024.3388273"
    assert len(replay["trace"]) == 1801
    assert all(row["power_db"] <= 1e-8 for row in replay["trace"])
    assert all("random_power_db" in row and "mf_power_db" in row for row in replay["trace"])
    assert any("not a reproduction" in warning for warning in replay["warnings"])
    json.dumps(replay, allow_nan=False)

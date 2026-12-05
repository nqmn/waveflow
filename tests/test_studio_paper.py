"""Numerical audit of the Johari et al. paper's author-manuscript references."""
import math

import numpy as np
import pytest

pytest.importorskip("flask")
from app.studio_paper import run_paper
from app.validators import ValidationError


def test_paper_measured_inputs_and_snr():
    bundle = run_paper({})
    assert bundle["action"] == "paper"
    result = bundle["result"]
    assert result["source_doi"] == "10.1109/ACCESS.2025.3624689"
    assert result["evm_off_pct"] == 57.30
    assert result["evm_on_pct"] == 24.39
    assert result["rssi_off_dbm"] == -56.82
    assert result["rssi_on_dbm"] == -43.71
    assert result["rssi_gain_db"] == pytest.approx(13.11, abs=1e-12)
    assert result["snr_off_db"] == pytest.approx(4.836907560652201, abs=1e-10)
    assert result["snr_on_db"] == pytest.approx(12.255763993725388, abs=1e-10)
    assert result["snr_gain_db"] == pytest.approx(7.418856433073187, abs=1e-10)
    assert result["evm_reduction_pct"] == pytest.approx(57.43455497382198, abs=1e-10)


def test_paper_preserves_ber_convention_mismatch():
    bundle = run_paper({})
    result = bundle["result"]
    assert result["ber_off"] == pytest.approx(0.04047496988923985, abs=1e-12)
    assert result["ber_on"] == pytest.approx(2.065384745559494e-5, abs=1e-12)
    assert result["q_function_ber_off"] == pytest.approx(0.006791874590454405, abs=1e-12)
    assert result["q_function_ber_on"] == pytest.approx(3.3488559831244235e-9, abs=1e-15)
    assert not result["paper_table_ber_compatible"]
    assert result["paper_q_form_table_compatible"]
    assert not result["all_checks_pass"]
    assert result["checks_failed"] == 2
    failed = {row["metric"] for row in bundle["rows"] if not row["pass"]}
    assert failed == {"WaveFlow BER OFF vs Table 2", "WaveFlow BER ON vs Table 2"}


def test_paper_phase_map_is_binary_and_independent():
    bundle = run_paper({})
    phase = bundle["phases"]["phase_grid"]
    ideal = np.radians(phase["ideal_deg"])
    quantized = np.asarray(phase["quantized_deg"])
    assert ideal.shape == quantized.shape == (16, 16)
    assert set(quantized.flat) == {0, 180}
    np.testing.assert_array_equal(quantized, np.where(np.cos(ideal) >= 0, 0, 180))
    error = np.degrees(np.angle(np.exp(1j * np.radians(phase["ideal_deg"] - quantized))))
    assert np.max(np.abs(error)) <= 90 + 1e-9
    assert bundle["result"]["phase_mismatch_count"] == 0


def test_paper_replay_is_repeatable_and_keeps_frozen_reference():
    original = run_paper({})
    assert original == run_paper({})
    changed = run_paper({"settings": {"paperEvmOffPct": 50}})
    assert changed["result"]["paper_inputs_modified"]
    assert changed["result"]["snr_off_db"] == pytest.approx(-20 * math.log10(0.5))
    row = next(row for row in changed["rows"] if row["metric"] == "SNR OFF")
    assert row["reference"] == 4.84
    assert not row["pass"]
    assert run_paper({}) == original


@pytest.mark.parametrize("settings", [
    None, {"paperEvmOffPct": 0}, {"paperEvmOnPct": float("inf")},
    {"paperRssiOffDbm": True}, {"paperRssiOnDbm": "x"},
])
def test_paper_rejects_invalid_measurement_overrides(settings):
    with pytest.raises(ValidationError):
        run_paper({"settings": settings})

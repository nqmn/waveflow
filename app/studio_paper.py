"""Reproducible numerical replay of Johari et al. (2025).

This action checks the reported SDR metrics against the corresponding WaveFlow
physics helpers and independent arithmetic. It cannot reproduce the RF choke,
CST simulation or over-the-air measurements: the measured EVM and RSSI are
inputs rather than simulation predictions.

Publisher: https://doi.org/10.1109/ACCESS.2025.3624689
Author manuscript (CC BY 4.0), Section VI-B and Table 2:
https://www.researchgate.net/publication/396844718_Design_and_SDR_Validation_of_a_58_GHz_1-bit_Reconfigurable_Intelligent_Surface_With_Optimized_RF_Choke
"""

import math

import numpy as np

from app.validators import ValidationError
from core.physics import Physics


PAPER_DOI = "10.1109/ACCESS.2025.3624689"
PUBLISHER_URL = "https://ieeexplore.ieee.org/document/11214371"
MANUSCRIPT_URL = (
    "https://www.researchgate.net/publication/396844718_"
    "Design_and_SDR_Validation_of_a_58_GHz_1-bit_Reconfigurable_"
    "Intelligent_Surface_With_Optimized_RF_Choke"
)

# Measured inputs and rounded reference outputs transcribed from the accepted
# author manuscript. IEEE's publisher abstract confirms EVM and the SNR gain.
_EVM_OFF = 57.30
_EVM_ON = 24.39
_RSSI_OFF = -56.82
_RSSI_ON = -43.71
_TABLE_BER_OFF = 6.79e-3
_TABLE_BER_ON = 3.35e-9

# Half a unit of the last displayed (rounded) decimal place.
_TOL_SNR_DB = 0.005 + 1e-12
_TOL_SNR_LINEAR = 0.005 + 1e-12
_TOL_BER_OFF = 0.5e-5
_TOL_BER_ON = 0.5e-11


def _measurement(settings, name, default, low, high):
    value = settings.get(name, default)
    if isinstance(value, bool):
        raise ValidationError(f"{name} must be numeric")
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{name} must be numeric")
    if not math.isfinite(value) or not low <= value <= high:
        raise ValidationError(f"{name} must be between {low} and {high}")
    return value


def _row(metric, reference, actual, tolerance, unit, basis, formula):
    reference, actual, tolerance = float(reference), float(actual), float(tolerance)
    return {
        "metric": metric,
        "reference": reference,
        "actual": actual,
        "tolerance": tolerance,
        "pass": abs(actual - reference) <= tolerance,
        "unit": unit,
        "basis": basis,
        "formula": formula,
    }


def run_paper(data):
    """Replay published EVM/RSSI and expose the Table 2 BER convention conflict.

    Optional sandbox inputs settings.paperEvmOffPct, paperEvmOnPct,
    paperRssiOffDbm, paperRssiOnDbm allow sensitivity analysis while keeping the
    published reference columns immutable. Schematic coordinates are illustrative
    and deliberately have no effect on this numerical audit.
    """
    if not isinstance(data, dict):
        raise ValidationError("Project must be an object")
    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise ValidationError("Settings must be an object")
    e_off = _measurement(settings, "paperEvmOffPct", _EVM_OFF, 0.001, 1000)
    e_on = _measurement(settings, "paperEvmOnPct", _EVM_ON, 0.001, 1000)
    rssi_off = _measurement(settings, "paperRssiOffDbm", _RSSI_OFF, -200, 100)
    rssi_on = _measurement(settings, "paperRssiOnDbm", _RSSI_ON, -200, 100)
    modified = (e_off, e_on, rssi_off, rssi_on) != (
        _EVM_OFF, _EVM_ON, _RSSI_OFF, _RSSI_ON
    )

    snr_off = Physics.evm_to_snr_dB(e_off)
    snr_on = Physics.evm_to_snr_dB(e_on)
    snr_gain = snr_on - snr_off
    snr_off_lin = 10 ** (snr_off / 10)
    snr_on_lin = 10 ** (snr_on / 10)
    ber_off = Physics.ber_qpsk_from_evm(e_off)
    ber_on = Physics.ber_qpsk_from_evm(e_on)

    # Eq. (10)'s printed erfc form and its printed Q-function argument imply
    # different values. Q(x) == 0.5*erfc(x/sqrt(2)); therefore Q(sqrt(2)/EVM)
    # is 0.5*erfc(1/EVM), NOT 0.5*erfc(1/(sqrt(2)*EVM)).
    # Compare independent math with the book-kept WaveFlow helper first, then
    # expose the two conventions' parity against Table 2 separately.
    rms_off, rms_on = e_off / 100.0, e_on / 100.0
    printed_erfc = lambda evm: 0.5 * math.erfc(1.0 / (math.sqrt(2) * evm))
    q_function = lambda evm: 0.5 * math.erfc(1.0 / evm)
    q_off, q_on = q_function(rms_off), q_function(rms_on)
    evm_pp = e_off - e_on
    evm_reduction = 100 * evm_pp / e_off
    rssi_gain = rssi_on - rssi_off

    rows = [
        _row("SNR OFF", 4.84, snr_off, _TOL_SNR_DB, "dB",
             "Table 2", "-20 log10(EVM/100)"),
        _row("SNR ON", 12.26, snr_on, _TOL_SNR_DB, "dB",
             "Table 2", "-20 log10(EVM/100)"),
        _row("SNR improvement", 7.42, snr_gain, _TOL_SNR_DB, "dB",
             "Table 2", "SNR_ON - SNR_OFF"),
        _row("SNR linear OFF", 3.05, snr_off_lin, _TOL_SNR_LINEAR, "ratio",
             "Table 2", "10**(SNR_dB/10)"),
        _row("SNR linear ON", 16.81, snr_on_lin, _TOL_SNR_LINEAR, "ratio",
             "Table 2", "10**(SNR_dB/10)"),
        _row("EVM reduction", 32.91, evm_pp, 0.005, "percentage points",
             "Table 2 (observed inputs)", "EVM_OFF - EVM_ON"),
        _row("EVM relative reduction", 57.4, evm_reduction, 0.05, "%",
             "Publisher abstract (observed inputs)", "100*(EVM_OFF-EVM_ON)/EVM_OFF"),
        _row("RSSI gain", 13.11, rssi_gain, 0.005, "dB",
             "Table 2 (observed inputs)", "RSSI_ON - RSSI_OFF"),
        _row("SNR OFF formula parity", -20 * math.log10(rms_off), snr_off, 1e-10,
             "dB", "Independent arithmetic", "-20 log10(EVM RMS)"),
        _row("SNR ON formula parity", -20 * math.log10(rms_on), snr_on, 1e-10,
             "dB", "Independent arithmetic", "-20 log10(EVM RMS)"),
        _row("BER OFF formula parity", printed_erfc(rms_off), ber_off, 1e-12,
             "probability", "Eq. 10 printed erfc form", "0.5 erfc(1/(sqrt(2)*EVM RMS))"),
        _row("BER ON formula parity", printed_erfc(rms_on), ber_on, 1e-12,
             "probability", "Eq. 10 printed erfc form", "0.5 erfc(1/(sqrt(2)*EVM RMS))"),
        _row("WaveFlow BER OFF vs Table 2", _TABLE_BER_OFF, ber_off, _TOL_BER_OFF,
             "probability", "Table 2 comparison", "0.5 erfc(1/(sqrt(2)*EVM RMS))"),
        _row("WaveFlow BER ON vs Table 2", _TABLE_BER_ON, ber_on, _TOL_BER_ON,
             "probability", "Table 2 comparison", "0.5 erfc(1/(sqrt(2)*EVM RMS))"),
        _row("Q-form BER OFF vs Table 2", _TABLE_BER_OFF, q_off, _TOL_BER_OFF,
             "probability", "Table 2 comparison", "Q(sqrt(2)/EVM RMS) = 0.5 erfc(1/EVM RMS)"),
        _row("Q-form BER ON vs Table 2", _TABLE_BER_ON, q_on, _TOL_BER_ON,
             "probability", "Table 2 comparison", "Q(sqrt(2)/EVM RMS) = 0.5 erfc(1/EVM RMS)"),
    ]

    # Illustrative normal-incidence 45-degree plane-wave phase profile at the
    # fabricated array's nominal 28-mm pitch (448-mm aperture / 16). This is a
    # quantizer check, NOT a reproduction of the paper's feed-specific phase map.
    k = 2 * math.pi * 5.8e9 / 299792458
    profile = np.mod(k * 0.028 * np.arange(16) * math.sin(math.pi / 4), 2 * math.pi)
    ideal = np.tile(profile, (16, 1))
    quantized = Physics.quantize_phase_to_bits(ideal, 1)
    discrete = np.where(np.cos(ideal) >= 0, 0.0, math.pi)
    mismatch_count = int(np.count_nonzero(~np.isclose(quantized, discrete, rtol=0, atol=1e-12)))
    max_phase_error_deg = float(np.degrees(np.max(np.abs(np.angle(np.exp(1j * (ideal - quantized)))))))
    phase_state_count = int(len(np.unique(quantized)))
    rows.extend([
        _row("1-bit phase states", 2, phase_state_count, 0, "states",
             "Binary phase law", "2**bits"),
        _row("Binary phase-map mismatch", 0, mismatch_count, 0, "elements",
             "Independent nearest-state rule", "0 if cos(phi)>=0 else pi"),
    ])

    # A one-sided bound is represented as a zero excess metric, not a target of
    # exactly 90 degrees for the maximum error of this particular array.
    rows.append(_row("Max phase error above bound", 0, max(0, max_phase_error_deg - 90),
                     1e-9, "degrees", "Binary phase law", "max(0, max_abs_error-90 degrees)"))

    table_parity = all(row["pass"] for row in rows
                       if row["metric"].startswith("WaveFlow BER"))
    result = {
        "source_doi": PAPER_DOI,
        "source_url": PUBLISHER_URL,
        "author_manuscript_url": MANUSCRIPT_URL,
        "model": "published SDR measurement replay; not full-wave simulation",
        "frequency_ghz": 5.8,
        "array_side": 16,
        "phase_bits": 1,
        "nominal_pitch_mm": 28,
        "evm_off_pct": e_off,
        "evm_on_pct": e_on,
        "evm_reduction_percentage_points": evm_pp,
        "evm_reduction_pct": evm_reduction,
        "rssi_off_dbm": rssi_off,
        "rssi_on_dbm": rssi_on,
        "rssi_gain_db": rssi_gain,
        "snr_off_db": snr_off,
        "snr_on_db": snr_on,
        "snr_gain_db": snr_gain,
        "snr_off_linear": snr_off_lin,
        "snr_on_linear": snr_on_lin,
        "ber_off": ber_off,
        "ber_on": ber_on,
        "q_function_ber_off": q_off,
        "q_function_ber_on": q_on,
        "table_ber_off": _TABLE_BER_OFF,
        "table_ber_on": _TABLE_BER_ON,
        "paper_table_ber_compatible": table_parity,
        "paper_inputs_modified": modified,
        "paper_q_form_table_compatible": all(row["pass"] for row in rows
                                             if row["metric"].startswith("Q-form BER")),
        "phase_state_count": phase_state_count,
        "phase_max_error_deg": max_phase_error_deg,
        "phase_mismatch_count": mismatch_count,
        "checks_passed": sum(row["pass"] for row in rows),
        "checks_failed": sum(not row["pass"] for row in rows),
        "all_checks_pass": all(row["pass"] for row in rows),
    }
    warnings = [
        "Measured EVM/RSSI from the author manuscript Table 2 are replay inputs, not simulated predictions. "
        "The IEEE publisher abstract independently confirms EVM and SNR improvement.",
        "Eq. 10 in the accepted author manuscript contains two non-equivalent BER expressions. "
        "WaveFlow's helper matches its printed erfc expression, whereas the reported BER estimates match "
        "the printed Q-function argument. The two failed Table 2 comparisons are retained, "
        "not calibrated away. They are not measured bit error rates.",
        "The illustrative binary phase profile is a normal-incidence plane-wave model, "
        "not the paper's measured antenna pattern or full-wave CST solution. The schematic is illustrative "
        "and is not used to predict the measured SDR metrics.",
    ]
    if modified:
        warnings.append("Replay inputs were edited. Published reference columns remain frozen for comparison.")
    return {
        "action": "paper",
        "result": result,
        "rows": rows,
        "phases": {
            "ris_name": "Illustrative Johari 45-degree plane-wave profile",
            "grid_size": 16,
            "bits": 1,
            "phase_grid": {
                "ideal_deg": np.degrees(ideal).tolist(),
                "quantized_deg": np.degrees(quantized).tolist(),
                "phase_states": (quantized / math.pi).astype(int).tolist(),
            },
        },
        "warnings": warnings,
        "source": {
            "title": "Design and SDR Validation of a 5.8 GHz 1-bit Reconfigurable Intelligent Surface With Optimized RF Choke",
            "authors": "Safpbri Johari et al.",
            "journal": "IEEE Access",
            "year": 2025,
            "volume": 13,
            "pages": "182556–182568",
            "doi": PAPER_DOI,
            "publisher_url": PUBLISHER_URL,
            "manuscript_url": MANUSCRIPT_URL,
            "reference": "Accepted author manuscript Section VI-B, Eq. 10 and Table 2; publisher abstract",
        },
    }

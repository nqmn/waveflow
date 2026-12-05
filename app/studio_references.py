"""Numerical reference actions for the optional Studio research workspace.

These are diagnostics with explicit assumptions, not new propagation engines.
Native link results are preserved; ideal planar pattern and published LOS checks
are kept separate so their values cannot be mistaken for measured RF performance.
"""
from copy import deepcopy
import math

import numpy as np

from app.validators import ValidationError


def _endpoints(data):
    from app.studio import _project, _select
    nodes, _, settings, selection = _project(data)
    by_name = {n["name"]: n for n in nodes}
    return tuple(by_name[_select(nodes, selection, kind)] for kind in ("ap", "ris", "ue")), settings


def _phase_metrics(response):
    grid = response["phases"]["phase_grid"]
    bits = response["phases"]["bits"]
    ideal = np.asarray(grid["ideal_deg"], dtype=float)
    quant = np.asarray(grid["quantized_deg"], dtype=float)
    step = 360 / 2**bits
    error = np.abs((quant - ideal + 180) % 360 - 180)
    allowed = np.isclose(quant / step, np.round(quant / step), atol=1e-8)
    return {
        "element_count": int(quant.size),
        "invalid_phase_count": int(np.count_nonzero(~allowed | (quant < 0) | (quant >= 360))),
        "max_phase_error_deg": float(error.max()),
        "phase_bits": bits,
    }


def _single_beam(data, run_project):
    (ap, ris, ue), _ = _endpoints(data)
    native = run_project({**data, "action": "connect"})
    return _beam_pattern_from_native(ap, ris, native)


def _beam_pattern_from_native(ap, ris, native):
    """Evaluate the array diagnostic from an already completed native link."""
    from app.studio import _freq, _number
    from core.physics import Physics
    from risnet.arrays.steering import linear_steering_phases, normalized_array_factor_dB

    original = native["result"]
    angle = float(original["beam_angle"])
    freq = _freq(ris["params"], _freq(ap["params"])) * 1e9
    side = _number(ris["params"], ["arraySize", "N"], 16, 2, 32, integer=True)
    bits = _number(ris["params"], "bits", 2, 1, 4, integer=True)
    wavelength = 3e8 / freq
    axis = (np.arange(side) - (side - 1) / 2) * wavelength / 2
    xx, yy = np.meshgrid(axis, axis)
    positions = np.column_stack((xx.ravel(), yy.ravel(), np.zeros(side * side)))
    ideal = linear_steering_phases(angle, wavelength, positions)
    quant = Physics.quantize_phase_to_bits(ideal, bits)
    def factor(phases, azimuth):
        return normalized_array_factor_dB(phases, positions, azimuth, freq)
    trace = [
        {"angle_deg": float(azimuth), "ideal_dB": factor(ideal, azimuth),
         "quantized_dB": factor(quant, azimuth)}
        for azimuth in range(-180, 181)
    ]
    result = dict(original)
    result.update(_phase_metrics(native))
    result.update(
        native_noise_floor_dBm=float(original["pwr_dBm"] - original["snr_dB"]),
        ideal_pattern_at_target_dB=factor(ideal, angle),
        quantized_pattern_at_target_dB=factor(quant, angle),
        pattern_model="ideal independent planar far-field array factor, half-wavelength spacing",
    )
    return {**native, "action": "single-beam", "result": result, "trace": trace,
            "warnings": ["The normalized ideal/quantized pattern is a separate planar-array diagnostic, not the incident-field RIS phase grid or a measured radiation pattern.",
                         "Native power/SNR are channel-model outputs, not independently measured ground truth."]}


def _phase_compare(data, run_project):
    (ap, ris, ue), _ = _endpoints(data)
    rows, runs = [], []
    for bits in range(1, 5):
        p = deepcopy(data)
        for node in p["nodes"]:
            if node["id"] == ris["id"]:
                node["params"]["bits"] = bits
        run = run_project({**p, "action": "connect"})
        runs.append(run)
        rows.append({"bits": bits, "phase_step_deg": 360 / 2**bits,
                     "quant_loss_dB": float(run["result"]["quant_loss_dB"]),
                     "snr_dB": float(run["result"]["snr_dB"]),
                     **_phase_metrics(run)})
    result = {"invalid_phase_count": sum(r["invalid_phase_count"] for r in rows),
              "all_phase_errors_bounded": all(r["max_phase_error_deg"] <= 180 / 2**r["bits"] + 1e-7 for r in rows)}
    for row in rows:
        result["loss_" + str(row["bits"]) + "bit_dB"] = row["quant_loss_dB"]
    return {"action": "phase-compare", "result": result, "rows": rows,
            "trace": rows, "phases": runs[0]["phases"], "selection": runs[0]["selection"],
            "warnings": ["Reference losses follow WaveFlow's RMS-sinc model with 0.95 element amplitude efficiency, not the ideal uniform-error coherent loss formula.",
                         "The phase bit sweep overrides the selected RIS bit setting for each comparison."]}


def _simris_reference(data):
    from app.studio import _freq, _number, _options
    from risnet.channels.simris import evaluate_simris_los_reference
    (ap, ris, ue), settings = _endpoints(data)
    options = _options(settings)
    frequency = _freq(ap["params"])
    if frequency not in (28.0, 73.0):
        raise ValidationError("Published SimRIS LOS reference is restricted to 28 or 73 GHz")
    if not math.isclose(_freq(ris["params"], frequency), frequency):
        raise ValidationError("AP and RIS frequencies must match")
    side = _number(ris["params"], ["arraySize", "N"], 16, 2, 32, integer=True)
    coords = [np.array([n["x"], n["y"], n["z"]], dtype=float) for n in (ap, ris, ue)]
    def evaluate(n):
        return evaluate_simris_los_reference(
            *coords, ris_side=n, frequency_GHz=frequency,
            environment=options["environment"], scenario=options["scenario"],
            include_direct_path=False,
        )
    actual = evaluate(side)
    g8, g16 = evaluate(8)["channel_gain_dB"], evaluate(16)["channel_gain_dB"]
    result = {k: actual[k] for k in ("channel_gain_dB", "path_gain_ap_ris_dB", "path_gain_ris_ue_dB",
                                    "ris_pattern_in_dB", "ris_pattern_out_dB", "theta_tx_ris_deg",
                                    "theta_ris_ue_deg", "frequency_GHz", "environment", "scenario")}
    result.update(gain_8_side_dB=g8, gain_16_side_dB=g16,
                  array_scaling_dB=g16-g8, array_side=side)
    return {"action": "simris-reference", "result": result,
            "rows": [{"array_side": n, "element_count": n*n, "channel_gain_dB": g}
                     for n, g in [(8,g8),(16,g16)]],
            "warnings": ["Deterministic LOS-only reference with ideal continuous phase alignment; excludes direct path, shadow fading, NLOS, hardware impairments and phase quantization.",
                         "This replays published-model equations, not the paper's full stochastic figures or measured channel data."]}


def run_reference(action, data, run_project):
    if action == "single-beam":
        return _single_beam(data, run_project)
    if action == "phase-compare":
        return _phase_compare(data, run_project)
    if action == "simris-reference":
        return _simris_reference(data)
    raise ValidationError("Unsupported research reference action")

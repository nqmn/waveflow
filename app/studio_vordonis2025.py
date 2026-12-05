"""Source-grounded Vordonis et al. (2025) beam-sweeping reference experiment.

Source: examples/script/content (1).pdf, arXiv:2502.10671v1. Equations 3–6
and Algorithm 1 are exercised in an ideal deterministic single-polarization
array. The reported *field-trial* aggregates are stored separately; the PDF
does not supply raw VNA data, element pitch, complex measured channels or
configuration matrices. This is not a reconstruction of those measurements.
"""
import math

import numpy as np

from app.validators import ValidationError
from risnet.arrays.quantization import quantize_uniform_phases
from risnet.arrays.steering import normalized_array_factor_dB, steering_unit_vector

_SOURCE = {
    "title": "Evaluating Beam Sweeping for AoA Estimation with an RIS Prototype: Indoor/Outdoor Field Trials",
    "author": "Dimitris Vordonis, Dimitris Kompostiotis, Vassilis Paliouras, George C. Alexandropoulos, Florin Grec",
    "year": 2025,
    "identifier": "arXiv:2502.10671v1",
    "url": "https://arxiv.org/abs/2502.10671",
    "repository_path": "examples/script/content (1).pdf",
    "sections": "Section II, Eqs. (3)–(6); Section III & Algorithm 1; Fig. 1; Section V-C & Figs. 5–8",
}
_C = 3e8  # Match the production far-field array primitive's convention.


def _array_positions(n, spacing):
    """A vertical square panel on the y-z plane; its normal points along +x."""
    coords = (np.arange(n, dtype=float) - (n - 1) / 2) * spacing
    y, z = np.meshgrid(coords, coords)
    return np.column_stack((np.zeros(n * n), y.ravel(), z.ravel()))


def _transfer(positions, frequency, incident_deg, departure_deg):
    """Eq. (3), using the array-vector sign convention of Eqs. (4)–(5)."""
    k = 2 * np.pi * frequency / _C
    kin = k * steering_unit_vector(incident_deg)
    kout = k * steering_unit_vector(departure_deg)
    return np.exp(1j * (positions @ (kout - kin)))


def _power(weights, transfer):
    """Eq. (3) normalized by N²; independent of any link-budget noise model."""
    return float(abs(np.sum(weights.ravel() * transfer.ravel()) / transfer.size) ** 2)


def _db(power):
    return 10.0 * math.log10(power) if power > 0.0 else None


def _uniform_closed_form_power(n, pitch_ratio, incident_deg, departure_deg):
    """Independent Dirichlet-kernel check for a uniform vertical panel."""
    phase = 2 * math.pi * pitch_ratio * (
        math.sin(math.radians(departure_deg)) - math.sin(math.radians(incident_deg)))
    denominator = n * math.sin(phase / 2.0)
    if abs(denominator) < 1e-12:
        return 1.0
    return (math.sin(n * phase / 2.0) / denominator) ** 2


def _column_row_scan(transfer, n, passes=1, objective="max"):
    """Algorithm 1 on one physical-polarization mask of shape n×n.

    The 32×64 configuration matrix in the paper has two controls per
    physical cell. Its adjacent dual-polarization column pair maps to one
    physical column here. Every accepted trial uses a deterministic Eq. (3)
    observation rather than a sampled, randomly changing channel.
    """
    target = transfer.reshape(n, n)
    weights = np.full((n, n), 1j, dtype=complex)
    best_power = _power(weights, target)
    history = [best_power]

    def accept(candidate, baseline):
        # Avoid false updates caused only by floating-point roundoff.
        return (candidate > baseline + 1e-14 if objective == "max"
                else candidate < baseline - 1e-14)

    for _ in range(passes):
        for column in range(n):
            weights[:, column] *= -1
            candidate = _power(weights, target)
            if accept(candidate, best_power):
                best_power = candidate
            else:
                weights[:, column] *= -1
        for row in range(n):
            weights[row, :] *= -1
            candidate = _power(weights, target)
            if accept(candidate, best_power):
                best_power = candidate
            else:
                weights[row, :] *= -1
        history.append(best_power)
    return weights.ravel().copy(), history


def _estimate(codebook, model, true_angles, scenario, minimum=False):
    rows = []
    for true in true_angles:
        transfer = model(true)
        scored = [(angle, _power(weights, transfer)) for angle, weights in codebook.items()]
        scored.sort(key=lambda pair: (pair[1] if minimum else -pair[1], pair[0]))
        best, second = scored[:2]
        tied = sum(abs(p - best[1]) <= max(1e-14, abs(best[1]) * 1e-12)
                   for _, p in scored)
        unique = tied == 1
        # Exact power nulls have no finite dB representation; retain a null
        # margin and report the actual linear powers separately.
        if minimum:
            ratio = second[1] / best[1] if best[1] > 1e-24 else None
        else:
            ratio = best[1] / second[1] if second[1] > 1e-24 else None
        rows.append({
            "scenario": scenario,
            "true_angle_deg": float(true),
            "estimated_angle_deg": float(best[0]) if unique else None,
            "error_deg": abs(float(true - best[0])) if unique else None,
            "ambiguous": not unique,
            "equivalent_best_count": tied,
            "runner_up_angle_deg": float(second[0]),
            "best_normalized_power": best[1],
            "runner_up_normalized_power": second[1],
            "margin_dB": _db(ratio) if ratio is not None else None,
        })
    return rows


def _max_error(rows):
    unique_errors = [row["error_deg"] for row in rows if row["error_deg"] is not None]
    return max(unique_errors) if unique_errors else None


def _azimuth(a, origin):
    return math.degrees(math.atan2(a["y"] - origin["y"], a["x"] - origin["x"]))


def _relative_azimuth(a, origin, normal):
    return (_azimuth(a, origin) - normal + 180.0) % 360.0 - 180.0


def _distance(a, b):
    return math.sqrt(sum((a[c] - b[c]) ** 2 for c in ("x", "y", "z")))


def run_aoa_paper(data):
    """Run source-derived beam sweeps; evaluate the editable project geometry."""
    from app.studio import _freq, _number, _project, _select

    nodes, _, settings, selection = _project(data)
    ap_name = _select(nodes, selection, "ap")
    ris_name = _select(nodes, selection, "ris")
    ue_name = _select(nodes, selection, "ue")
    ap, ris, ue = (next(n for n in nodes if n["name"] == name)
                   for name in (ap_name, ris_name, ue_name))
    if any(n["type"] == "wall" for n in nodes):
        raise ValidationError("The Vordonis ideal array-factor reference does not model walls")
    n = _number(ris["params"], ["arraySize", "N"], 32, 2, 32, integer=True)
    bits = _number(ris["params"], "bits", 1, 1, 1, integer=True)
    frequency_ghz = _freq(ris["params"], _freq(ap["params"], 3.55))
    if not math.isclose(_freq(ap["params"], frequency_ghz), frequency_ghz, rel_tol=1e-9):
        raise ValidationError("AP and RIS frequencies must match")
    frequency = frequency_ghz * 1e9
    normal = _number(ris["params"], ["normalAngle", "normal_angle_deg"], 0, -360, 360)
    pitch_ratio = _number(ris["params"], "paperSpacingLambda", 0.5, 0.1, 2.0)
    incident = _relative_azimuth(ap, ris, normal)
    focus = _relative_azimuth(ue, ris, normal)
    d_tx, d_rx = _distance(ap, ris), _distance(ue, ris)
    if min(d_tx, d_rx) <= 0:
        raise ValidationError("AP/UE must not coincide with RIS")
    if not (-90 <= incident <= 90 and -90 <= focus <= 90):
        raise ValidationError("Select a same-side incident and receiver azimuth inside [-90°,90°]")
    if not math.isclose(ap["z"], ris["z"], abs_tol=1e-7) or not math.isclose(ue["z"], ris["z"], abs_tol=1e-7):
        raise ValidationError("This paper reference uses equal-height nodes and zero elevation")
    environment = settings.get("paperEnvironment", settings.get("environment", "outdoor"))
    if environment not in ("outdoor", "indoor"):
        raise ValidationError("paperEnvironment must be outdoor or indoor")

    positions = _array_positions(n, pitch_ratio * _C / frequency)
    outdoor = list(range(0, 61, 5))
    indoor = list(range(0, 46, 15))
    transfers = {}

    def model(angle):
        if angle not in transfers:
            transfers[angle] = _transfer(positions, frequency, incident, angle)
        return transfers[angle]

    # The offline codebook is generated exclusively from modeled candidate
    # directions, then evaluated against every source-specified test position.
    offline = {}
    for angle in outdoor:
        offline[angle], _ = _column_row_scan(model(angle), n, passes=1)
    outdoor_rows = _estimate(offline, model, outdoor, "outdoor offline modeled")
    indoor_rows = _estimate(offline, model, indoor, "indoor offline modeled (no multipath)")
    adapted_max, adapted_min = {}, {}
    monotone_max, monotone_min = True, True
    for angle in indoor:
        adapted_max[angle], max_history = _column_row_scan(model(angle), n, passes=2, objective="max")
        adapted_min[angle], min_history = _column_row_scan(model(angle), n, passes=2, objective="min")
        monotone_max &= all(b >= a - 1e-14 for a, b in zip(max_history, max_history[1:]))
        monotone_min &= all(b <= a + 1e-14 for a, b in zip(min_history, min_history[1:]))
    max_rows = _estimate(adapted_max, model, indoor, "indoor adaptive max modeled")
    min_rows = _estimate(adapted_min, model, indoor, "indoor adaptive min modeled", minimum=True)
    rows = outdoor_rows + indoor_rows + max_rows + min_rows

    # Independent numerical checks of the array-factor implementation:
    # Eq. (6) guarantees continuous matched phase yields normalized A=1;
    # WaveFlow's production UPA far-field primitive must agree with Eq. (3)
    # after absorbing the incoming phase into effective per-element phases.
    focus_transfer = model(focus)
    ideal = np.conj(focus_transfer)
    quantized, _ = quantize_uniform_phases(np.angle(ideal) - np.pi / 2.0, bits)
    nearest_binary = np.exp(1j * (quantized + np.pi / 2.0))
    greedy, history = _column_row_scan(focus_transfer, n)
    k = 2 * np.pi * frequency / _C
    incident_phase = positions @ (k * steering_unit_vector(incident))
    trace = []
    primitive_errors = []
    for angle in range(-60, 61):
        normalized = _power(greedy, model(angle))
        # Core primitive intentionally clips display to [-60,0] dB.
        own_db = float(np.clip(10 * np.log10(max(normalized, 1e-20)), -60, 0))
        core_db = normalized_array_factor_dB(
            np.angle(greedy) - incident_phase, positions, angle, frequency)
        primitive_errors.append(abs(own_db - core_db))
        trace.append({
            "x": angle,
            "y": own_db,
            "kind": "ideal normalized array-factor (dB, floor -60 for display)",
            "continuous_y": float(np.clip(10 * np.log10(max(_power(ideal, model(angle)), 1e-20)), -60, 0)),
            "nearest_binary_y": float(np.clip(10 * np.log10(max(_power(nearest_binary, model(angle)), 1e-20)), -60, 0)),
        })
    matched_peak_errors = [abs(_power(np.conj(model(a)), model(a)) - 1.0) for a in outdoor]
    homogeneous = np.full(n * n, 1j, dtype=complex)
    uniform_errors = [
        abs(_power(homogeneous, model(a)) - _uniform_closed_form_power(n, pitch_ratio, incident, a))
        for a in range(-90, 91)
    ]
    finite_margins = [r["margin_dB"] for r in outdoor_rows if r["margin_dB"] is not None]
    min_margin = min(finite_margins) if finite_margins else None
    max_outdoor_error = _max_error(outdoor_rows)
    max_indoor_error = _max_error(indoor_rows)
    nominal = (
        n == 32 and math.isclose(frequency_ghz, 3.55, abs_tol=1e-9)
        and math.isclose(incident, -15.0, abs_tol=1e-3)
        and math.isclose(d_tx, 8.5 if environment == "outdoor" else 5.5, abs_tol=1e-4)
        and math.isclose(d_rx, 8.5, abs_tol=1e-4)
        and math.isclose(ris["z"], 1.3, abs_tol=1e-8)
        and math.isclose(pitch_ratio, 0.5, abs_tol=1e-10)
        and any(math.isclose(focus, angle, abs_tol=1e-3)
                for angle in (outdoor if environment == "outdoor" else indoor))
    )
    result = {
        "model": "Vordonis Eq. (3) ideal normalized far-field array factor; Algorithm 1",
        "array_side": n, "physical_elements": n * n, "bits": bits,
        "frequency_GHz": frequency_ghz, "assumed_spacing_lambda": pitch_ratio,
        "tx_azimuth_deg": incident, "focus_azimuth_deg": focus,
        "tx_ris_distance_m": d_tx, "ris_rx_distance_m": d_rx,
        "environment": environment, "paper_nominal_geometry": nominal,
        "paper_frequency_low_GHz": 3.4,
        "paper_frequency_high_GHz": 3.6,
        "paper_vna_frequency_samples": 801,
        "paper_reported_tx_ris_distance_m": 8.5 if environment == "outdoor" else 5.5,
        "paper_reported_ris_rx_distance_m": 8.5,
        "paper_reported_height_m": 1.3,
        "paper_tx_azimuth_deg": -15.0,
        "paper_physical_element_count": 1024,
        "paper_dual_polarization_control_count": 2048,
        "outdoor_rx_step_deg": 5,
        "indoor_rx_step_deg": 15,
        "outdoor_codebook_size": len(outdoor),
        "indoor_test_positions": len(indoor),
        "outdoor_model_max_error_deg": max_outdoor_error,
        "outdoor_reported_max_error_deg": 0.0,
        "outdoor_model_min_margin_dB": min_margin,
        "outdoor_reported_min_margin_dB": 5.0,
        "outdoor_margin_difference_dB": min_margin - 5.0 if min_margin is not None else None,
        "outdoor_model_error_difference_deg": max_outdoor_error,
        "outdoor_ambiguous_count": sum(row["ambiguous"] for row in outdoor_rows),
        "outdoor_reported_margin_met": bool(min_margin is not None and min_margin >= 5.0
                                            and not any(row["ambiguous"] for row in outdoor_rows)),
        "indoor_model_max_error_deg": max_indoor_error,
        "indoor_reported_max_error_deg": 10.0,
        "indoor_model_error_difference_deg": max_indoor_error - 10.0 if max_indoor_error is not None else None,
        "indoor_offline_ambiguous_count": sum(row["ambiguous"] for row in indoor_rows),
        "indoor_adaptive_max_model_error_deg": _max_error(max_rows),
        "indoor_adaptive_max_reported_error_deg": 0.0,
        "indoor_adaptive_max_ambiguous_count": sum(row["ambiguous"] for row in max_rows),
        "indoor_adaptive_min_model_mismatch_count": sum(row["error_deg"] is not None and row["error_deg"] > 0 for row in min_rows),
        "indoor_adaptive_min_model_ambiguous_count": sum(row["ambiguous"] for row in min_rows),
        "indoor_adaptive_min_model_unresolved_count": sum(row["ambiguous"] or row["error_deg"] > 0 for row in min_rows),
        "indoor_adaptive_min_reported_mismatch_count": 1,
        "max_continuous_peak_error": max(matched_peak_errors),
        "max_uniform_closed_form_difference": max(uniform_errors),
        "max_core_array_factor_difference_dB": max(primitive_errors),
        "focus_continuous_normalized_power": _power(ideal, focus_transfer),
        "focus_nearest_binary_normalized_power": _power(nearest_binary, focus_transfer),
        "focus_greedy_initial_normalized_power": history[0],
        "focus_greedy_final_normalized_power": history[-1],
        "adaptive_max_monotone": bool(monotone_max),
        "adaptive_min_monotone": bool(monotone_min),
    }
    states = np.where(greedy.imag >= 0, 0, 1).reshape(n, n)
    # Explicit ±90° physical phase states; UI legend may show the equivalent
    # {0,180°} binary indices (global phase reference shift has no effect on A).
    phases = {
        "ris_name": ris["name"], "grid_size": n, "bits": bits,
        "phase_reference_offset_deg": 90,
        "phase_grid": {
            "phase_states": states.tolist(),
            "quantized_deg": (90 + 180 * states).tolist(),
        },
    }
    warnings = [
        "Paper figures use measurements (VNA S21); only aggregate reported values are compared. "
        "No raw VNA powers, measured codebook states or channel samples are supplied in the PDF.",
        "Half-wavelength element pitch is an assumption; one polarization of the 32×32 physical "
        "array is modeled (the paper's 32×64 matrix is dual-polarization control columns).",
        "Ideal deterministic Eq. (3), not full radiation gain Eq. (2): element pattern, direct path, "
        "hardware response, mutual coupling, multipath, frequency selectivity and ground bounce are omitted. "
        "Indoor/outdoor modeled sweeps differ only in evaluated directions; no measured indoor data are fabricated.",
        "The shown normalized dB trace is an array factor, not received signal power or a link-budget SNR.",
        "Equal numerical power scores are marked ambiguous; an arbitrary tie is not treated as successful AoA estimation. "
        "In an ideal planar-wave model row flips can cancel all azimuths, so the minimization result is not a field-trial replica.",
    ]
    if not nominal:
        warnings.append("Edited project parameters differ from the paper geometry or nominal example; "
                        "published figures are context, not ground truth for this variant.")
    diagonal = math.sqrt(2.0) * (n - 1) * pitch_ratio * _C / frequency
    far_field = 2.0 * diagonal * diagonal / (_C / frequency)
    if min(d_tx, d_rx) < far_field:
        warnings.append("The ideal planar-wave assumption is illustrative at these finite distances; "
                        "the conservative diagonal-aperture Fraunhofer distance is %.2f m." % far_field)
    return {
        "action": "vordonis2025",
        "result": result, "rows": rows, "trace": trace, "phases": phases,
        "selection": {"ap": ap_name, "ris": ris_name, "ue": ue_name},
        "warnings": warnings,
        "source": dict(_SOURCE),
    }

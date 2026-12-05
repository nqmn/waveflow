"""Liu, Gao and Zhang (2024): reproducible 1-bit ULA quantization-beam audit.

Reference: IEEE Wireless Communications Letters 13(7), 1793–1797.
https://doi.org/10.1109/LWC.2024.3388273
Numerical parameters and reference values are from examples/script/content.pdf,
Eqs. (8), (28), (31)-(35) and Figures 2–4. This is an ideal far-field array
factor calculation, not a full-wave RF simulation or a reproduction of absolute
capacity/path-loss figures.
"""

import math

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.signal import find_peaks

from app.validators import ValidationError
from risnet.arrays.quantization import quantize_uniform_phases
from risnet.arrays.steering import linear_steering_phases


_PAPER_DOI = "10.1109/LWC.2024.3388273"
_M = 256
_TX = 30.0
_FREQ_GHZ = 30.0
_WAVELENGTH = 299792458.0 / (_FREQ_GHZ * 1e9)
_POSITIONS = np.column_stack((
    np.arange(_M) * _WAVELENGTH / 2, np.zeros(_M), np.zeros(_M)
))
_RX_ANGLES = (90, 105, 120, 135, 150, 165)
_MF_ANGLES = (100, 110, 120, 130, 140)
_ANGLE_TOL = 0.15  # Fig. 4 reports maximum deviation less than this value.


def _row(metric, reference, actual, tolerance, unit, basis, formula):
    reference, actual, tolerance = float(reference), float(actual), float(tolerance)
    return {
        "metric": metric, "reference": reference, "actual": actual,
        "tolerance": tolerance, "pass": abs(reference - actual) <= tolerance,
        "unit": unit, "basis": basis, "formula": formula,
    }


def _steer(angle):
    return linear_steering_phases(angle, _WAVELENGTH, _POSITIONS, (0, 0, 0))


def _ideal(angle):
    """Production steering, combined incident and outgoing phase (Eq. 8)."""
    return np.mod(_steer(_TX) + _steer(angle), 2 * np.pi)


def _power(angles, phases):
    """Independent Eq. 8 ULA evaluation; |w^H a_C|² / M².

    Angles are measured from the positive array axis, not array broadside.
    Unlike a one-hop array factor this includes the fixed incident direction.
    """
    angles = np.asarray(angles, dtype=float)
    combined = np.cos(np.deg2rad(_TX)) + np.cos(np.deg2rad(angles))
    steering = np.exp(-1j * np.pi * combined[..., None] * np.arange(_M))
    coeff = np.exp(-1j * phases)
    return np.abs(np.sum(steering * coeff, axis=-1) / _M) ** 2


def _quantization_direction(main):
    """Corollary 3: the conjugate steering vector has the same real-weight power."""
    gamma = -2 * math.cos(math.radians(_TX)) - math.cos(math.radians(main))
    possible = [gamma + 2 * n for n in range(-2, 3)
                if -1 - 1e-12 <= gamma + 2 * n <= 1 + 1e-12]
    return [math.degrees(math.acos(min(1, max(-1, x)))) for x in possible]


def _strong_peaks(phases):
    """Numerically identify strong peaks independently of the closed form.

    Scan the whole visible interval, then refine maxima with sub-grid scalar
    optimization. Include boundary peaks if the sampled pattern rises there.
    'Strong' means at least half the strongest peak power (-3 dB); for the six
    published cases, this uniquely retains the two beams or the single specular
    beam, excluding lower sidelobes.
    """
    grid = np.linspace(0.0, 180.0, 3601)
    power = _power(grid, phases)
    indices = list(find_peaks(power)[0])
    if power[0] >= power[1]:
        indices.append(0)
    if power[-1] >= power[-2]:
        indices.append(len(grid) - 1)
    peaks = []
    for i in indices:
        if power[i] < power.max() * 0.5:
            continue
        if i == 0 or i == len(grid) - 1:
            angle = float(grid[i])
            gain = float(power[i])
        else:
            opt = minimize_scalar(
                lambda t: -float(_power(t, phases)),
                bounds=(grid[i - 1], grid[i + 1]), method="bounded",
                options={"xatol": 1e-10},
            )
            angle = float(opt.x)
            gain = -float(opt.fun)
        peaks.append((angle, gain))
    return sorted(peaks, key=lambda p: p[1], reverse=True)


def _nearest_locked(ideal, map_bits):
    """A map locks each element to {0,pi} or {pi/2,3pi/2}."""
    offsets = map_bits * (np.pi / 2)
    local, states = quantize_uniform_phases(ideal - offsets, 1)
    return local + offsets, states


def _fused_map():
    """Eq. 31–34: the majority type of 2-bit MRC quantization over five Rx."""
    ideals = np.stack([_ideal(angle) for angle in _MF_ANGLES])
    _, states = quantize_uniform_phases(ideals, 2)
    return (np.sum(states % 2, axis=0) > len(_MF_ANGLES) / 2).astype(int), ideals


def _db(power):
    return 10 * np.log10(np.maximum(power, 1e-12))


def _seed(settings):
    raw = settings.get("liuSeed", 42)
    try:
        if isinstance(raw, bool) or not math.isfinite(float(raw)) or float(raw) != int(raw):
            raise ValueError
        value = int(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValidationError("liuSeed must be an integer in [0, 4294967295]")
    if not 0 <= value <= 4294967295:
        raise ValidationError("liuSeed must be an integer in [0, 4294967295]")
    return value


def run_quantization_paper(data):
    """Fixed published Fig. 2–4 benchmark and seeded MF map demonstration.

    The only editable setting is settings.liuSeed, used for the illustrative
    random-prephasing baseline. Benchmark angles and spacing are locked to the
    published source. Graph node coordinates are for illustration only.
    """
    if not isinstance(data, dict):
        raise ValidationError("Project must be an object")
    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise ValidationError("Settings must be an object")
    seed = _seed(settings)
    rows, angle_errors, details = [], [], []
    fig2 = None
    for main in _RX_ANGLES:
        ideal = _ideal(main)
        analytical_phase = -np.pi * (
            math.cos(math.radians(_TX)) + math.cos(math.radians(main))
        ) * np.arange(_M)
        phase_delta = np.angle(np.exp(1j * (ideal - analytical_phase)))
        phases, states = quantize_uniform_phases(ideal, 1)
        predicted = _quantization_direction(main)[0]
        peaks = _strong_peaks(phases)
        main_peak = min(peaks, key=lambda p: abs(p[0] - main))
        if len(peaks) > 1:
            quant_peak = max((p for p in peaks if p != main_peak), key=lambda p: p[1])
        else:
            quant_peak = main_peak
        angle_error = abs(predicted - quant_peak[0])
        angle_errors.append(angle_error)
        details.append({
            "target_angle_deg": float(main), "analytic_quant_angle_deg": predicted,
            "numerical_quant_angle_deg": quant_peak[0], "main_beam_angle_deg": main_peak[0],
            "error_deg": angle_error, "strong_peak_count": len(peaks),
        })
        rows.append(_row(
            f"Fig. 4 quantization beam, Rx {main}°", predicted, quant_peak[0],
            _ANGLE_TOL, "degrees", "Corollary 3 vs independently searched array-factor peak",
            "acos(-2 cos(Tx)-cos(Rx)+2n), feasible cosine",
        ))
        rows.append(_row(
            f"Main beam, Rx {main}°", main, main_peak[0],
            _ANGLE_TOL, "degrees", "Numerical peak vs target",
            "argmax |w^H a_C|²/M² near intended beam",
        ))
        if main == 120:
            fig2 = dict(details[-1], ideal=ideal, phases=phases, states=states,
                        phase_error=float(np.degrees(np.max(np.abs(phase_delta)))))
        if main == 150:
            specular = details[-1]

    max_error = max(angle_errors)
    equal_power_delta = abs(float(_power(120, fig2["phases"]))
                            - float(_power(fig2["analytic_quant_angle_deg"], fig2["phases"])))
    rows.extend([
        _row("Fig. 2 printed analytical direction", 39.829,
             fig2["analytic_quant_angle_deg"], 0.002, "degrees", "Published Fig. 2 rounded value",
             "Corollary 3"),
        _row("Fig. 2 printed numerical direction", 39.833,
             fig2["numerical_quant_angle_deg"], 0.002, "degrees", "Published Fig. 2 numerical value",
             "Full-interval numerical peak search"),
        _row("Fig. 4 maximum direction error", 0, max_error, _ANGLE_TOL,
             "degrees", "Published Fig. 4 upper bound (<0.15°)",
             "max(abs(analytic - searched))"),
        _row("Fig. 3 specular strong peak count", 1, specular["strong_peak_count"], 0,
             "beams", "Published Fig. 3 single-beam condition",
             "Count peaks at least half the global peak power"),
        _row("Binary states, Fig. 2", 2, len(np.unique(fig2["states"])), 0, "states",
             "Traditional 1-bit RIS", "2**1"),
        _row("Combined steering vs Eq. 8", 0, fig2["phase_error"], 1e-8,
             "degrees", "Independent closed form", "wrapped angle difference"),
        _row("Conjugate-beam power equality", 0, equal_power_delta, 1e-12,
             "normalized power", "Real binary weights, Corollary 3",
             "abs(P(main target) - P(conjugate direction))"),
    ])

    # Optional, reproducible illustration of the paper's map-fusion algorithm.
    # The baseline seed is ours, since the authors' random map is unspecified.
    fused, mf_ideals = _fused_map()
    random_map = np.random.default_rng(seed).integers(0, 2, size=_M)
    mf_codewords, _ = _nearest_locked(mf_ideals, fused)
    random_codewords, _ = _nearest_locked(mf_ideals, random_map)
    fused_reference = np.array([
        sum(math.cos(phi) ** 2 < math.sin(phi) ** 2 for phi in column) >= 3
        for column in mf_ideals.T
    ], dtype=int)
    # For these angles no nearest-state tie exists; ties would require a convention.
    map_mismatch = int(np.count_nonzero(fused != fused_reference))
    codeword_parity = (np.rint(mf_codewords / (np.pi / 2)).astype(int) % 2)
    map_violation_count = int(np.count_nonzero(codeword_parity != fused))
    gain_rows = [
        {
            "target_angle_deg": float(angle),
            "mf_power_db": float(_db(_power(angle, mf_codewords[i]))),
            "random_power_db": float(_db(_power(angle, random_codewords[i]))),
        }
        for i, angle in enumerate(_MF_ANGLES)
    ]
    for row in gain_rows:
        row["mf_improvement_db"] = row["mf_power_db"] - row["random_power_db"]
    mean_gain = float(np.mean([row["mf_improvement_db"] for row in gain_rows]))
    rows.extend([
        _row("MF majority-map mismatch", 0, map_mismatch, 0, "elements",
             "Eq. 31–34 vs independent sine/cosine comparison", "majority(nearest type)"),
        _row("MF fixed-type codeword violations", 0, map_violation_count, 0, "entries",
             "Eq. 35 codeword feasibility", "count(codeword phase parity != fused map)"),
    ])

    angles = np.linspace(0, 180, 1801)
    traditional_db = _db(_power(angles, fig2["phases"]))
    random_db = _db(_power(angles, random_codewords[2]))
    mf_db = _db(_power(angles, mf_codewords[2]))
    trace = [
        {"angle_deg": float(a), "power_db": float(p), "random_power_db": float(r),
         "mf_power_db": float(m)}
        for a, p, r, m in zip(angles, traditional_db, random_db, mf_db)
    ]
    result = {
        "source_doi": _PAPER_DOI,
        "source_url": f"https://doi.org/{_PAPER_DOI}",
        "model": "ideal far-field ULA with half-wavelength spacing",
        "frequency_ghz": _FREQ_GHZ,
        "element_count": _M,
        "spacing_wavelengths": 0.5,
        "tx_angle_deg": _TX,
        "target_angle_deg": 120.0,
        "analytic_quant_angle_deg": fig2["analytic_quant_angle_deg"],
        "numerical_quant_angle_deg": fig2["numerical_quant_angle_deg"],
        "main_beam_angle_deg": fig2["main_beam_angle_deg"],
        "peak_error_deg": fig2["error_deg"],
        "max_fig4_error_deg": max_error,
        "binary_phase_state_count": int(len(np.unique(fig2["states"]))),
        "specular_beam_angle_deg": specular["main_beam_angle_deg"],
        "specular_strong_peak_count": specular["strong_peak_count"],
        "mf_codeword_count": len(_MF_ANGLES),
        "mf_phase_violation_count": map_violation_count,
        "mf_map_mismatch_count": map_mismatch,
        "mf_average_gain_db_over_single_random_map": mean_gain,
        "random_seed": seed,
        "checks_passed": sum(row["pass"] for row in rows),
        "checks_total": len(rows),
        "all_checks_pass": all(row["pass"] for row in rows),
    }
    return {
        "action": "liu2024",
        "result": result,
        "rows": rows,
        "trace": trace,
        "angle_sweep": details,
        "mf_gain_rows": gain_rows,
        "mf_map": fused.tolist(),
        "mf_codewords_deg": np.degrees(mf_codewords).tolist(),
        "mf_target_angles_deg": list(_MF_ANGLES),
        "phases": {
            "ris_name": "Fig. 2 traditional 1-bit ULA",
            "grid_size": 1, "array_shape": [1, _M], "bits": 1,
            "phase_grid": {
                "ideal_deg": np.degrees(fig2["ideal"])[None, :].tolist(),
                "quantized_deg": np.degrees(fig2["phases"])[None, :].tolist(),
                "phase_states": fig2["states"][None, :].tolist(),
            },
        },
        "warnings": [
            "This is the published ideal 256-element ULA, not a 16×16 planar surface. "
            "Angles are measured from the array axis, and graph node coordinates do not drive this fixed reference.",
            "Fig. 2–4 are checked with an independent numerical array-factor peak search; "
            "the 0.15° tolerance is the paper's reported maximum angular discrepancy, not a physical measurement uncertainty.",
            "The five-direction map-fusion codebook follows Eqs. 31–35 with the published target directions. "
            "The random map uses our specified seed and is not the authors' original map. "
            "Reported gain is an illustrative mean difference at target directions, not a reproduction of Figs. 5–6 "
            "absolute capacity or path-loss results. No hardware/nonideal RF losses are modeled.",
        ],
        "source": {
            "title": "Quantization Beam Analysis and Codebook Design for One-Bit Reconfigurable Intelligent Surface",
            "authors": "Yihong Liu, Feifei Gao, Lei Zhang",
            "journal": "IEEE Wireless Communications Letters",
            "year": 2024, "volume": 13, "issue": 7, "pages": "1793–1797",
            "doi": _PAPER_DOI, "publisher_url": f"https://doi.org/{_PAPER_DOI}",
            "repository_reference": "examples/script/content.pdf",
            "reference": "Eq. 8, Corollary 3, Eqs. 31–35, Figs. 2–4; illustrative MF codebook",
        },
    }

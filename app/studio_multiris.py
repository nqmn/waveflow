"""Reproducible parallel multi-RIS experiments for WaveFlow Studio.

The selection experiment calls the established WaveFlow link engine separately
for every candidate. The cooperative experiment is a separate, explicitly
idealized, narrowband SISO free-space field model; it is not a multi-hop
LightRIS/SimRIS implementation or an electromagnetic solver.

For panel i (M_i coherently focused isotropic elements), its centre-path
complex coefficient is

    h_i = sqrt(G_t G_r) M_i rho_i (lambda/(4*pi))**2 / (d_ti*d_ir)
          * exp(-j 2*pi (d_ti+d_ir)/lambda).

A common panel phase offset theta_i rotates h_i without changing its modulus.
The total normalized received power is |sum_i h_i exp(j theta_i)|**2.
Element focusing is assumed perfect; only the common inter-panel offset is
quantized here. This provides a controlled benchmark for coherent combination,
not calibrated predictions for real panels.
"""
from copy import deepcopy
import cmath
import math
from numbers import Real

from app.validators import ValidationError

_C = 299792458.0
_TAU = 2.0 * math.pi
_MAX_RIS = 8


def _db(ratio):
    """Avoid non-finite JSON for an exact cancellation."""
    return 10.0 * math.log10(ratio) if ratio > 0.0 else None


def _distance(a, b):
    return math.sqrt(sum((a[k] - b[k]) ** 2 for k in ("x", "y", "z")))


def _rotate(z, offset):
    return z * cmath.exp(1j * offset)


def _phase_deg(rad):
    return math.degrees(rad) % 360.0


def _best_joint_phases(coefficients, bits):
    """Find the global maximum of the discrete common-panel phase codebook.

    For any target direction alpha, the projection of the sum onto alpha is
    maximized independently by each panel's closest allowed phase. The allowed
    choice changes only at a finite set of angular midpoints. At the true
    optimal sum direction, such projection-maximizing choices must attain the
    global maximum norm. Enumerating every constant-choice interval therefore
    solves the joint discrete problem exactly, with at most sum(2**bits_i)
    intervals (instead of the Cartesian product).
    """
    if not coefficients or len(coefficients) != len(bits):
        raise ValueError("One codebook size is required for every coefficient")
    base_angles = [cmath.phase(z) for z in coefficients]
    steps = [_TAU / (2 ** b) for b in bits]
    boundaries = sorted({
        (base + step * (k + 0.5)) % _TAU
        for base, step, b in zip(base_angles, steps, bits)
        for k in range(2 ** b)
    })
    best_power = -1.0
    best_offsets = None
    best_sum = None
    for index, start in enumerate(boundaries):
        end = boundaries[index + 1] if index + 1 < len(boundaries) else boundaries[0] + _TAU
        alpha = (start + (end - start) / 2.0) % _TAU
        offsets = []
        for base, step, b in zip(base_angles, steps, bits):
            level = math.floor(((alpha - base) % _TAU) / step + 0.5) % (2 ** b)
            offsets.append(level * step)
        combined = sum(_rotate(z, theta) for z, theta in zip(coefficients, offsets))
        power = abs(combined) ** 2
        if power > best_power:
            best_power = power
            best_offsets = offsets
            best_sum = combined
    return best_offsets, best_sum


def _native_selection(data, ap, ue, panels, run_project):
    candidates = []
    for panel in panels:
        child = deepcopy(data)
        child["action"] = "connect"
        child["selection"] = {
            **child.get("selection", {}),
            "ap": ap["name"], "ue": ue["name"], "ris": panel["name"],
        }
        candidates.append((panel, run_project(child)["result"]))
    return _rank_native_links(ap, ue, candidates)


def _rank_native_links(ap, ue, candidates):
    """Rank per-route native results without re-executing the transmitter."""
    rows = []
    for panel, metrics in candidates:
        snr = metrics.get("snr_dB")
        power = metrics.get("pwr_dBm")
        # Only finite native link estimates are ranked; a numerical estimate
        # does not constitute proof that the candidate is physically feasible.
        feasible = (
            isinstance(snr, Real) and math.isfinite(snr)
            and isinstance(power, Real) and math.isfinite(power)
        )
        rows.append({
            "ris": panel["name"],
            "distance_tx_m": _distance(ap, panel),
            "distance_rx_m": _distance(panel, ue),
            "beam_angle_deg": metrics.get("beam_angle"),
            "pwr_dBm": power if feasible else None,
            "snr_dB": snr if feasible else None,
            "engine": metrics.get("channel_model_used", "unknown"),
            "engine_fallback_reason": metrics.get("channel_model_fallback_reason"),
            "feasible": feasible,
            "fov_clamped": bool(metrics.get("fov_clamped", False)),
        })
    rows.sort(key=lambda row: (
        not row["feasible"], -row["snr_dB"] if row["feasible"] else 0.0, row["ris"]
    ))
    if not rows[0]["feasible"]:
        raise ValidationError("No RIS candidate returned a finite native link")
    for rank, row in enumerate(rows, 1):
        row["rank"] = rank if row["feasible"] else None
    best = rows[0]
    return {
        "action": "multi-select",
        "selection": {"ap": ap["name"], "ue": ue["name"], "ris": best["ris"]},
        "result": {
            "candidate_count": len(rows),
            "feasible_count": sum(row["feasible"] for row in rows),
            "best_ris": best["ris"],
            "best_snr_dB": best["snr_dB"],
            "best_pwr_dBm": best["pwr_dBm"],
            "best_beam_angle_deg": best["beam_angle_deg"],
            "engine_used": best["engine"],
        },
        "rows": rows,
        "trace": [
            {"x": row["rank"], "y": row["snr_dB"], "ris": row["ris"]}
            for row in rows if row["feasible"]
        ],
        "warnings": [
            "Feasible here means a finite native estimate, not hardware feasibility; "
            "inspect the per-row FOV-clamped flag.",
            "Independent native links are ranked by SNR; no simultaneous RIS combination, "
            "serial multi-hop/channel coupling or graph execution is implied.",
            "The same project settings and seed are forwarded to every candidate. "
            "Each row reports the actual native engine and, when applicable, fallback.",
        ],
    }


def _cooperative(nodes, edges, ap, ue, panels):
    # Local import avoids a module-level cycle when Studio dispatches to us.
    from app.studio import _freq, _number

    if any(node["type"] == "wall" for node in nodes):
        raise ValidationError("The cooperative free-space reference does not model walls")
    panel_ids = {panel["id"] for panel in panels}
    if any(edge["source"] in panel_ids and edge["target"] in panel_ids for edge in edges):
        raise ValidationError("Cooperative combining uses parallel RIS paths, not RIS-to-RIS cascades")

    tx = ap["params"]
    rx = ue["params"]
    freq_ghz = _freq(tx)
    wavelength = _C / (freq_ghz * 1e9)
    tx_dbm = _number(tx, ["powerDbm", "power_dBm"], 20, -100, 40)
    bandwidth_hz = _number(tx, ["bandwidthMHz", "bandwidth_MHz"], 20, 0.1, 1000) * 1e6
    gain_tx_db = _number(tx, ["antennaGainDb", "antenna_gain_dBi"], 3, -30, 50)
    gain_rx_db = _number(rx, ["antennaGainDb", "antenna_gain_dBi"], 3, -30, 50)
    noise_figure = _number(rx, ["noiseFigureDb", "noise_figure_dB"], 6, 0, 40)
    noise_dbm = -174.0 + 10.0 * math.log10(bandwidth_hz) + noise_figure
    common = 10.0 ** ((gain_tx_db + gain_rx_db) / 20.0) * (wavelength / (4.0 * math.pi)) ** 2
    coefficients, bits, rows = [], [], []
    near_field = []
    for panel in panels:
        p = panel["params"]
        if not math.isclose(_freq(p, freq_ghz), freq_ghz, rel_tol=1e-9, abs_tol=1e-12):
            raise ValidationError("All cooperative RIS panels must use the selected AP frequency")
        n = _number(p, ["arraySize", "N"], 16, 2, 32, integer=True)
        b = _number(p, "bits", 2, 1, 4, integer=True)
        rho = _number(p, "reflectionMagnitude", 1.0, 0.0, 1.0)
        d1, d2 = _distance(ap, panel), _distance(panel, ue)
        if min(d1, d2) < wavelength:
            raise ValidationError("Every cooperative centre-to-centre hop must be at least one wavelength")
        # Conservative Fraunhofer distance for the square lambda/2 grid,
        # measured relative to its diagonal. Warn rather than pretend the
        # idealized far-field model is a near-field solver.
        aperture_diagonal = math.sqrt(2.0) * (n - 1) * wavelength / 2.0
        far_field_m = 2.0 * aperture_diagonal ** 2 / wavelength
        if min(d1, d2) < far_field_m:
            near_field.append(panel["name"])
        modulus = common * (n ** 2) * rho / (d1 * d2)
        # Modulo keeps angle evaluation well-conditioned for long paths.
        propagation_phase = -_TAU * ((d1 + d2) % wavelength) / wavelength
        h = cmath.rect(modulus, propagation_phase)
        coefficients.append(h)
        bits.append(b)
        single_db = _db(abs(h) ** 2)
        rows.append({
            "ris": panel["name"],
            "distance_tx_m": d1,
            "distance_rx_m": d2,
            "path_length_m": d1 + d2,
            "element_count": n ** 2,
            "reflection_magnitude": rho,
            "bits": b,
            "channel_amplitude": abs(h),
            "channel_real": h.real,
            "channel_imag": h.imag,
            "propagation_phase_deg": _phase_deg(propagation_phase),
            "single_pwr_dBm": tx_dbm + single_db if single_db is not None else None,
        })
    amplitudes = [abs(z) for z in coefficients]
    best_power = max(a * a for a in amplitudes)
    if best_power <= 0.0:
        raise ValidationError("At least one cooperative RIS must have nonzero reflection magnitude")

    offsets, combined = _best_joint_phases(coefficients, bits)
    optimized_power = abs(combined) ** 2
    zero_power = abs(sum(coefficients)) ** 2
    # Cauchy/triangle upper bound; also attainable with continuous offsets.
    continuous_power = math.fsum(amplitudes) ** 2
    incoherent_power = math.fsum(a * a for a in amplitudes)
    if continuous_power > 1.0:
        raise ValidationError("Ideal free-space coherent gain exceeds passive power conservation; "
                              "choose larger separation or smaller antenna gains/panels")
    path_lengths = [row["path_length_m"] for row in rows]
    differential_delay_s = (max(path_lengths) - min(path_lengths)) / _C
    for row, h, offset in zip(rows, coefficients, offsets):
        row["optimized_phase_deg"] = _phase_deg(offset)
        z = _rotate(h, offset)
        row["optimized_channel_real"] = z.real
        row["optimized_channel_imag"] = z.imag
        row["optimized_channel_phase_deg"] = _phase_deg(cmath.phase(z))

    optimized_dbm = tx_dbm + _db(optimized_power)
    best_dbm = tx_dbm + _db(best_power)
    result = {
        "candidate_count": len(rows),
        "best_ris": max(rows, key=lambda rr: rr["channel_amplitude"])["ris"],
        "model": "ideal narrowband parallel RIS scalar field (not LightRIS/SimRIS)",
        "frequency_GHz": freq_ghz,
        "wavelength_m": wavelength,
        "power_tx_dBm": tx_dbm,
        "noise_power_dBm": noise_dbm,
        "differential_delay_ns": differential_delay_s * 1e9,
        "bandwidth_delay_product": bandwidth_hz * differential_delay_s,
        "best_single_pwr_dBm": best_dbm,
        "optimized_pwr_dBm": optimized_dbm,
        "optimized_snr_dB": optimized_dbm - noise_dbm,
        "optimized_gain_over_best_dB": _db(optimized_power / best_power),
        "continuous_gain_over_best_dB": _db(continuous_power / best_power),
        "zero_phase_gain_over_best_dB": _db(zero_power / best_power),
        "incoherent_gain_over_best_dB": _db(incoherent_power / best_power),
        "optimized_normalized_power": optimized_power,
        "continuous_normalized_power": continuous_power,
        "best_single_normalized_power": best_power,
        "zero_phase_normalized_power": zero_power,
        "incoherent_normalized_power": incoherent_power,
        "optimization": "exact finite phase-codebook projection enumeration",
    }
    payload = {
        "action": "cooperative",
        "selection": {"ap": ap["name"], "ue": ue["name"], "ris": result["best_ris"]},
        "result": result,
        "rows": rows,
        "warnings": [
            "Ideal narrowband SISO free-space model: assumes perfect element-level focusing, "
            "isotropic elements, known channel phases and independent parallel paths.",
            "Per-panel bits quantize only the common phase offset between panels; "
            "element-level quantization losses, direct path, interference, blockage and coupling are not modeled.",
            "Not LightRIS, SimRIS, serial multi-hop or full-wave EM. Wired graph edges are "
            "not used to calculate the free-space path; selected AP/UE and panel positions are used.",
        ],
    }
    if near_field:
        payload["warnings"].append(
            "Far-field assumption is not satisfied at the shorter hop for "
            + ", ".join(near_field) + "; absolute link values are only illustrative."
        )
    if bandwidth_hz * differential_delay_s > 0.1:
        payload["warnings"].append(
            "Relative path phase varies substantially over the chosen bandwidth; "
            "results describe centre-frequency combination, not wideband OFDM performance."
        )
    if len(coefficients) == 2:
        # Demonstrate independent continuous-phase co-/anti-alignment. The
        # cancellation check is expressed in linear power so exact nulls need
        # no artificial logarithmic floor.
        z0, z1 = coefficients
        opposed = _rotate(z0, -cmath.phase(z0)) + _rotate(z1, math.pi - cmath.phase(z1))
        residual = abs(opposed) ** 2 / continuous_power
        result["opposed_pair_residual_ratio"] = residual
        result["opposed_pair_expected_residual_ratio"] = (amplitudes[0] - amplitudes[1]) ** 2 / continuous_power
        result["opposed_pair_phase_type"] = "continuous counter-phase reference (not quantized)"
        # Keep first panel fixed at its optimized phase and sweep the common
        # second-panel offset; this illustrates phase alignment/cancellation,
        # rather than pretending to be an azimuth radiation pattern.
        first = _rotate(z0, offsets[0])
        trace = []
        for angle in range(0, 361, 5):
            ratio = abs(first + _rotate(z1, math.radians(angle))) ** 2 / best_power
            trace.append({
                "x": angle,
                # Treat round-off at mathematical cancellation as a numerical
                # null; never invent a physical dB floor. Keep the linear ratio.
                "y": _db(ratio) if ratio > 1e-24 else None,
                "power_ratio": ratio,
                "kind": "second panel common phase sweep (gain in dB)",
            })
        payload["trace"] = trace
    return payload


def run_multiris(action, data, run_project):
    """Execute a bounded parallel multi-RIS reference experiment."""
    from app.studio import _project, _select

    if action not in ("multi-select", "cooperative"):
        raise ValidationError("Unsupported multi-RIS reference action")
    nodes, edges, settings, selection = _project(data)
    panels = sorted((n for n in nodes if n["type"] == "ris"), key=lambda n: n["name"])
    if not 2 <= len(panels) <= _MAX_RIS:
        raise ValidationError("Multi-RIS experiments require 2 to 8 RIS panels")
    ap_name = _select(nodes, selection, "ap")
    ue_name = _select(nodes, selection, "ue")
    ap = next(n for n in nodes if n["name"] == ap_name)
    ue = next(n for n in nodes if n["name"] == ue_name)
    if action == "multi-select":
        return _native_selection(data, ap, ue, panels, run_project)
    return _cooperative(nodes, edges, ap, ue, panels)

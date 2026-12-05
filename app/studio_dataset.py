"""Bounded Studio adapter for the native CLI beam dataset generators.

Use the original sampling, RF metrics, label definitions, and CSV flatteners.
All results are returned in-memory as the Predictor's tabular dataset schema.
No file paths, shell commands, or arbitrary code are accepted.
"""
from hashlib import sha256
import json
import math
import random
from time import perf_counter

import numpy as np

from app.studio_predictor import DATASET_SCHEMA, MAX_ROWS, _number, _require
from controller.beamsweeping.ml.tools import dataset_builder as geometric
from controller.beamsweeping.ml.tools import dataset_builder_simris as simris
from controller.beamsweeping.ml.tools import dataset_builder_static as static
from controller.beamsweeping.ml.features import PROBE_COLUMNS
from utils.lightris import build_lightris_config


MODES = ("ris-aware", "stratified", "static", "simris")
MAX_SIMRIS_ROWS = 200
MAX_STRATIFIED_BINS = 5000
PROBE_FEATURES = ["d_ap_ris", "aoa_sin", "aoa_cos", *PROBE_COLUMNS]
SIMRIS_BUDGET = {"txPower": 20, "apGain": 3, "ueGain": 3, "bandwidthMHz": 20,
                 "noiseFigure": 6, "phaseBits": 2}
LABEL_SEMANTICS = {
    "ris-aware": "Signed geometric deflection from RIS→AP azimuth to RIS→UE azimuth (deg).",
    "stratified": "Signed geometric deflection from RIS→AP azimuth to RIS→UE azimuth (deg).",
    "static": "Unsigned magnitude of geometric deflection between the RIS→AP and RIS→UE azimuths (deg).",
    "simris": "Signed SimRIS near-optimal beam deflection from RIS→AP azimuth (deg); "
              "native 0.5 dB near-maximum tie-break toward geometric aim.",
}


def _config(data):
    nodes = data.get("nodes")
    _require(isinstance(nodes, list), "Dataset generator requires project nodes")
    generators = [node for node in nodes if isinstance(node, dict) and node.get("type") == "dataset-generator"]
    _require(len(generators) == 1, "Project needs exactly one Dataset Generator")
    p = generators[0].get("params", {})
    _require(isinstance(p, dict), "Dataset Generator parameters must be an object")

    def get(name, default, lo, hi, integer=False):
        return _number(p.get(name, default), name, lo, hi, integer=integer)

    mode = p.get("mode", "ris-aware")
    _require(isinstance(mode, str) and mode in MODES, "Unsupported dataset generation mode")
    count = get("samples", 100, 1, MAX_SIMRIS_ROWS if mode == "simris" else MAX_ROWS, True)
    seed = get("seed", 42, 0, 2**32 - 1, True)
    cfg = {"mode": mode, "samples": count, "seed": seed}
    cfg["maxDeflection"] = get("maxDeflection", 180, 1, 180)

    # Bounds represent RIS placement for RIS-aware generation, the variable
    # UE for static mode, and all three radios otherwise (as in the CLI).
    for axis, low, high, default_min, default_max in (
        ("x", 0 if mode == "simris" else -100, 75 if mode == "simris" else 100, 0, 20),
        ("y", 0 if mode == "simris" else -100, 50 if mode == "simris" else 100, 0, 20),
        ("z", .1 if mode == "simris" else 0, 3.4 if mode == "simris" else 20, .5, 3),
    ):
        mn, mx = axis + "Min", axis + "Max"
        cfg[mn], cfg[mx] = get(mn, default_min, low, high), get(mx, default_max, low, high)
        _require(cfg[mn] < cfg[mx], f"{mn} must be smaller than {mx}")

    if mode == "ris-aware":
        cfg["distanceMin"] = get("distanceMin", 5, .5, 50)
        cfg["distanceMax"] = get("distanceMax", 7, .5, 50)
        _require(cfg["distanceMin"] <= cfg["distanceMax"], "distanceMin must not exceed distanceMax")
    elif mode == "stratified":
        for axis, default in (("X", 13), ("Y", 13), ("Z", 3)):
            cfg["bins" + axis] = get("bins" + axis, default, 1, 20, True)
        _require(math.prod(cfg["bins" + axis] for axis in "XYZ") <= MAX_STRATIFIED_BINS,
                 f"Stratified bin product must not exceed {MAX_STRATIFIED_BINS}")
    elif mode == "static":
        for prefix, pos in (("ap", static.AP_POSITION), ("ris", static.RIS_POSITION)):
            for axis, default in zip("XYZ", pos):
                cfg[prefix + axis] = get(prefix + axis, float(default), 0 if axis == "Z" else -100,
                                         20 if axis == "Z" else 100)
        _require(math.hypot(cfg["apX"] - cfg["risX"], cfg["apY"] - cfg["risY"]) > 1e-6,
                 "Static AP and RIS must have distinct XY positions for the azimuth label")
    elif mode == "simris":
        cfg["scenario"] = get("scenario", 1, 1, 2, True)
        cfg["scanStep"] = get("scanStep", 5, 5, 30)

    cfg["frequencyGHz"] = get("frequencyGHz", 5.8, .5, 100)
    cfg["risElements"] = get("risElements", 16, 1, 16 if mode == "simris" else 64, True)

    if mode == "simris":
        # The native SimRIS builder converts each wide-beam gain to probe SNR
        # with a fixed offset. Preserve its exact CLI budget and semantics.
        cfg.update(SIMRIS_BUDGET)
    else:
        for name, default, low, high, integer in (
            ("txPower", 20, -30, 60, False), ("apGain", 3, -20, 40, False),
            ("ueGain", 3, -20, 40, False), ("bandwidthMHz", 20, .1, 1000, False),
            ("noiseFigure", 6, 0, 30, False), ("phaseBits", 2, 0, 8, True),
        ):
            cfg[name] = get(name, default, low, high, integer)
    return cfg


def _physics(cfg):
    # All three CLI main() builders override efficiency to 0.95; the other
    # inherited loss terms use the native LightRIS defaults (dB).
    return build_lightris_config({
        "tx_power_dBm": cfg["txPower"],
        "ap_antenna_gain_dBi": cfg["apGain"],
        "ue_antenna_gain_dBi": cfg["ueGain"],
        "bandwidth_mhz": cfg["bandwidthMHz"],
        "noise_figure_dB": cfg["noiseFigure"],
        "frequency_ghz": cfg["frequencyGHz"],
        "ris_elements_per_side": cfg["risElements"],
        "phase_bits": cfg["phaseBits"],
        "element_efficiency": .95,
    })


def _bounds(cfg):
    box = {f"{a}_{end.lower()}": cfg[a + end] for a in "xyz" for end in ("Min", "Max")}
    return {name: dict(box) for name in ("ap", "ris", "ue")}


def _feasible_stratified_count(bounds, bins, cfg):
    """Bound native attempts before sampling; the equal-size cycles repeat.

    Recreate only the native position preparation, not the sample/physics
    implementation. Same seed and bin sizes are used by the CLI sampler.
    A request exceeding the single cycle's accepted layouts would duplicate
    rows and could exhaust the CLI's very large retry budget.
    """
    rng = random.Random(cfg["seed"])
    positions = [geometric.stratified_positions(bounds[name], bins[name], rng)
                 for name in ("ap", "ris", "ue")]
    for pos in positions:
        rng.shuffle(pos)
    return sum(geometric.compute_theta_rcv(ap, ris, ue) <= cfg["maxDeflection"]
               for ap, ris, ue in zip(*positions))


def _rows(cfg, bounds, physics):
    mode, n, seed, limit = (cfg[k] for k in ("mode", "samples", "seed", "maxDeflection"))
    if mode == "ris-aware":
        rng = random.Random(seed)
        samples = (geometric.generate_ris_aware_sample(
            bounds, limit, (cfg["distanceMin"], cfg["distanceMax"]), rng, physics,
            z_range=(cfg["zMin"], cfg["zMax"]),
        ) for _ in range(n))
        return geometric.FIELDNAMES, [geometric.flatten_sample(sample) for sample in samples]

    if mode == "stratified":
        bins = {key: tuple(cfg["bins" + axis] for axis in "XYZ") for key in bounds}
        feasible = _feasible_stratified_count(bounds, bins, cfg)
        _require(n <= feasible,
                 f"Stratified settings provide {feasible} distinct feasible layouts; "
                 "reduce samples, increase bins or loosen maxDeflection")
        samples = geometric.generate_stratified_samples(bounds, limit, n, bins, seed, physics)
        return geometric.FIELDNAMES, [geometric.flatten_sample(v) for v in samples.values()]

    if mode == "static":
        ap, ris = (np.array([cfg[prefix + axis] for axis in "XYZ"]) for prefix in ("ap", "ris"))
        samples = static.generate_static_dataset(n, bounds["ue"], limit, seed, ap, ris, physics)
        return static.FIELDNAMES, [static.flatten_sample(v) for v in samples.values()]

    grid = np.arange(-180., 180., cfg["scanStep"])
    rows = [simris.build_simris_sample(
        bounds, physics, cfg["risElements"], cfg["frequencyGHz"], cfg["scenario"],
        channel_seed=seed * 1_000_003 + i, phi_grid=grid, max_deflection=limit,
    ) for i in range(n)]
    return simris.FIELDNAMES, rows


def _validate_rows(columns, values, cfg):
    _require(len(values) == cfg["samples"],
             f"Generated only {len(values)} of {cfg['samples']} requested samples; inspect bounds and angle limit")
    rows = [[float(row[col]) for col in columns] for row in values]
    _require(all(math.isfinite(v) and abs(v) <= 1e12 for row in rows for v in row),
             "Native dataset contains out-of-range or non-finite cells; change generation parameters")
    _require(len({tuple(row) for row in rows}) == len(rows), "Generated duplicate dataset rows")
    # Check CLI rejection-loop outcome and label conventions independently of
    # mode. SimRIS constrains sampled geometry, NOT its stochastic best beam.
    ap, ris, ue = [[columns.index(f"{radio}_{axis}") for axis in "xyz"]
                   for radio in ("ap", "ris", "ue")]
    for row in rows:
        ap_pos, ris_pos, ue_pos = [np.array([row[i] for i in indices]) for indices in (ap, ris, ue)]
        _require(all(np.linalg.norm(pos[:2] - ris_pos[:2]) > 1e-9 for pos in (ue_pos, ap_pos)),
                 "Native dataset contains coincident azimuth coordinates")
        _require(geometric.compute_theta_rcv(ap_pos, ris_pos, ue_pos) <= cfg["maxDeflection"] + 1e-7,
                 "Native generator failed the geometric deflection constraint; loosen maxDeflection")
    return rows


def _warnings(mode, cfg):
    warnings = [
        "Simulated data only; validation on independent real measurements is still required.",
        "best_angle is a relative deflection, not an absolute azimuth; do not wire it directly to an azimuth controller.",
        "Do not train on post-steering snr_dB/rssi_dBm, label-equivalent AoD/UE coordinates, or oracle diagnostics "
        "unless explicitly studying a known-geometry surrogate. They can leak the answer.",
        "No independent capture/scene groups are implied by the sampling seed; a row holdout is not real-world generalization.",
    ]
    if mode == "static":
        warnings.extend([
            "One AP/RIS installation only. Native static mode has unsigned labels and does not emit probe measurements.",
            "Suggested d_ris_ue requires an independent range measurement. It cannot uniquely determine all bearings.",
        ])
    else:
        warnings.append("Suggested features use known infrastructure geometry and pre-decision simulated probe feedback, not UE positions.")
    if mode == "ris-aware":
        warnings.append("XY bounds constrain RIS placement only; AP and UE are sampled at the configured distances and may fall outside XY bounds.")
    if mode == "simris":
        warnings.extend([
            "Native SimRIS generator scans continuous phase beams; maxDeflection constrains geometry, not the resulting stochastic beam.",
            "Native CLI probe SNR uses a fixed budget (20 dBm, 3+3 dBi, 20 MHz, 6 dB NF); its signed label selects near-optimal "
            "beams within 0.5 dB of the maximum with a geometry-aware tie-break. LightRIS diagnostic columns and SimRIS "
            "probe feedback are distinct models.",
            "SimRIS indoor sampling uses the native CLI's unconstrained random geometry, without strict published GUI layout preflight.",
        ])
        if cfg["frequencyGHz"] not in (28, 73):
            warnings.append("Published SimRIS examples target 28 or 73 GHz; this frequency is outside those benchmark bands.")
    return warnings


def generate_dataset(data, seeded):
    """Create a native dataset with exact CLI columns, without mutating project.

    seeded is Studio's shared RNG lock/context manager (restores NumPy's
    state). Save/restore Python random state inside that same lock, because
    the legacy static and SimRIS CLI builders use the global random module.
    """
    cfg = _config(data)
    start = perf_counter()
    physics = _physics(cfg)
    with seeded(cfg["seed"]):
        state = random.getstate()
        try:
            random.seed(cfg["seed"])
            columns, values = _rows(cfg, _bounds(cfg), physics)
        finally:
            random.setstate(state)
    columns = list(columns)
    rows = _validate_rows(columns, values, cfg)
    fingerprint = sha256(json.dumps({"columns": columns, "rows": rows}, separators=(",", ":"),
                                    allow_nan=False).encode()).hexdigest()
    mode = cfg["mode"]
    features = ["d_ris_ue"] if mode == "static" else list(PROBE_FEATURES)
    warnings = _warnings(mode, cfg)
    provenance = {
        "mode": mode, "parameters": cfg, "target": "best_angle",
        "target_semantics": LABEL_SEMANTICS[mode],
        "suggested_features": features, "fingerprint": fingerprint,
        "physics": physics, "warnings": warnings,
    }
    dataset = {"schema": DATASET_SCHEMA, "columns": columns, "rows": rows,
               "source_kind": "generated-rf", "provenance": provenance}
    target_values = [row[columns.index("best_angle")] for row in rows]
    return {
        "action": "dataset-generate", "dataset": dataset,
        "result": {
            "mode": mode, "row_count": len(rows), "column_count": len(columns),
            "requested_samples": cfg["samples"], "target": "best_angle",
            "target_semantics": LABEL_SEMANTICS[mode], "suggested_features": features,
            "fingerprint": fingerprint, "label_min_deg": min(target_values), "label_max_deg": max(target_values),
            "seed": cfg["seed"], "elapsed_seconds": perf_counter() - start,
            "warnings": warnings,
        },
        "warnings": warnings,
    }

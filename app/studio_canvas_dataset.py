"""Generate supervised RF data from a frozen Studio canvas.

This mode repeatedly invokes Studio's existing native connect action. It does
not implement a second RF model, optimise a phase codebook, or execute an
arbitrary graph. Candidate links are independently evaluated in the same
scenario with the same per-sample seed.
"""
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
import math
import random
from time import perf_counter

from app.studio_predictor import DATASET_SCHEMA, MAX_COLUMNS, _number, _require
from app.validators import ValidationError


MAX_PANELS = 4
MAX_ROWS_BY_ENGINE = {"lightris": 200, "simris": 60}
MAX_CALLS_BY_ENGINE = {"lightris": 600, "simris": 180}
ENGINE_CODES = {"lightris": 0, "simris": 1}
FEATURES = ["ue_x", "ue_y", "ue_z", "tx_power_dbm", "frequency_ghz", "wall_dx", "wall_dy"]
PHYSICAL_TYPES = {"ap", "ris", "ue", "wall", "human"}
BASE_COLUMNS = [
    "sample_index", "channel_seed", "ap_x", "ap_y", "ap_z",
    *FEATURES, "best_ris_index", "beam_azimuth_deg", "best_snr_db",
]
PANEL_SUFFIXES = [
    "x", "y", "z", "snr_db", "power_dbm", "applied_azimuth_deg",
    "normal_deg", "engine", "fallback", "wall_loss_db",
]


def _fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def _choice(params, key, default, options):
    val = params.get(key, default)
    _require(isinstance(val, str) and val in options,
             f"{key} must be one of {', '.join(sorted(options))}")
    return val


def _config(nodes, settings):
    generators = [n for n in nodes if n["type"] == "dataset-generator"]
    _require(len(generators) == 1, "Project needs exactly one Dataset Generator")
    p = generators[0]["params"]
    engine = _choice(settings, "engine", "lightris", MAX_ROWS_BY_ENGINE)
    environment = _choice(settings, "environment", "indoor", {"indoor", "outdoor"})
    scenario = _number(settings.get("scenario", 1), "scenario", 1, 2, integer=True)

    def get(key, default, minimum, maximum, integer=False):
        return _number(p.get(key, default), key, minimum, maximum, integer)

    cfg = {
        "mode": "canvas", "engine": engine, "environment": environment, "scenario": scenario,
        "samples": get("samples", 60, 1, MAX_ROWS_BY_ENGINE[engine], True),
        "seed": get("seed", 42, 0, 2**32 - 1, True),
        "sampling": _choice(p, "sampling", "random", {"random", "grid", "trajectory", "fixed"}),
        "panelMode": _choice(p, "panelMode", "selected", {"selected", "parallel"}),
        "targetSource": _choice(p, "targetSource", "ue", {"ue", "human"}),
        "powerMode": _choice(p, "powerMode", "fixed", {"fixed", "sweep"}),
        "frequencyMode": _choice(p, "frequencyMode", "fixed", {"fixed", "sweep"}),
        "wallMotion": _choice(p, "wallMotion", "fixed", {"fixed", "translate"}),
    }

    def pair(prefix, lo_default, hi_default, lo, hi):
        minimum, maximum = prefix + "Min", prefix + "Max"
        cfg[minimum] = get(minimum, lo_default, lo, hi)
        cfg[maximum] = get(maximum, hi_default, lo, hi)
        _require(cfg[minimum] <= cfg[maximum], f"{minimum} must not exceed {maximum}")

    if cfg["sampling"] != "fixed":
        for axis, radius in (("X", 3), ("Y", 3), ("Z", 0)):
            pair("offset" + axis, -radius, radius, -100, 100)
    else:
        for axis in "XYZ":
            cfg["offset" + axis + "Min"] = cfg["offset" + axis + "Max"] = 0.0
    if cfg["powerMode"] == "sweep":
        pair("txPower", 10, 20, -100, 40)
    if cfg["frequencyMode"] == "sweep":
        pair("frequency", 5.8, 5.8, 0.01, 300)
    if cfg["wallMotion"] == "translate":
        for axis in "XY":
            pair("wallOffset" + axis, -1, 1, -100, 100)
    else:
        for axis in "XY":
            cfg["wallOffset" + axis + "Min"] = cfg["wallOffset" + axis + "Max"] = 0.0
    return cfg


def _select(nodes, kind, requested):
    options = [node for node in nodes if node["type"] == kind]
    if requested in (None, ""):
        _require(len(options) == 1, f"Select a {kind.upper()} (found {len(options)})")
        return options[0]
    matches = [n for n in options if requested in (n["id"], n["name"])]
    _require(matches, f"Selected {kind.upper()} does not exist: {requested}")
    _require(len(matches) == 1, f"Ambiguous {kind.upper()} selection: {requested}")
    return matches[0]


def _candidates(nodes, edges, selection, cfg):
    ap, ue = (_select(nodes, typ, selection.get(typ)) for typ in ("ap", "ue"))
    rf_pairs = {
        (e["source"], e["target"]) for e in edges
        if e.get("sourceHandle") == "rf-out" and e.get("targetHandle") == "rf-in"
    }
    panels = sorted(
        (r for r in nodes if r["type"] == "ris"
         and (ap["id"], r["id"]) in rf_pairs and (r["id"], ue["id"]) in rf_pairs),
        key=lambda n: n["id"],
    )
    _require(panels, "Canvas generation requires wired AP → RIS → UE links (RF OUT → RF IN)")
    if cfg["panelMode"] == "selected":
        panel = _select(nodes, "ris", selection.get("ris"))
        _require(panel in panels, "Selected RIS must be wired AP → RIS → UE")
        panels = [panel]
    _require(len(panels) <= MAX_PANELS, f"Canvas generation supports up to {MAX_PANELS} candidate RIS panels")
    # Native connect resolves an ID or name, so a selected ID must not shadow
    # another same-type radio's name (Studio allows cross ID/name collisions).
    for endpoint in [ap, ue, *panels]:
        _require(not any(n["type"] == endpoint["type"] and n["id"] != endpoint["id"]
                         and n["name"] == endpoint["id"] for n in nodes),
                 f"Ambiguous endpoint ID {endpoint['id']}: also used as another {endpoint['type']} name")
    limit = MAX_CALLS_BY_ENGINE[cfg["engine"]]
    _require(cfg["samples"] * len(panels) <= limit,
             f"Samples × RIS panels must not exceed {limit} native link evaluations for {cfg['engine']}")
    return ap, ue, panels


def _param(params, aliases, default, low, high):
    val = next((params[name] for name in aliases if name in params), default)
    return _number(val, aliases[0], low, high)


def _lerp(bounds, fraction):
    a, b = bounds
    return a + (b - a) * fraction


def _fraction(index, count):
    return index / (count - 1) if count > 1 else 0.0


def _offsets(cfg):
    count = cfg["samples"]
    bounds = [(cfg["offset" + axis + "Min"], cfg["offset" + axis + "Max"]) for axis in "XYZ"]
    if cfg["sampling"] == "random":
        rng = random.Random(cfg["seed"])
        return [[rng.uniform(a, b) for a, b in bounds] for _ in range(count)]
    if cfg["sampling"] == "grid":
        # Build a Cartesian grid in only the variable dimensions. When count
        # isn't an exact grid size, pick equally spaced flattened grid indices,
        # retaining the boundary corners and the exact requested sample count.
        active_dims = sum(a != b for a, b in bounds)
        if active_dims == 0:
            return [[a for a, _ in bounds] for _ in range(count)]
        if count == 1:
            return [[(a + b) / 2 for a, b in bounds]]
        levels = math.ceil(count ** (1 / active_dims))
        while levels ** active_dims < count:
            levels += 1
        grid = list(product(*[
            [a] if a == b else [_lerp((a, b), i / (levels - 1)) for i in range(levels)]
            for a, b in bounds
        ]))
        return [grid[round(_fraction(i, count) * (len(grid) - 1))] for i in range(count)]
    # Trajectory = inclusive straight line in XYZ. Fixed has zero bounds.
    return [[_lerp(pair, _fraction(i, count)) for pair in bounds] for i in range(count)]


def _make_scene(nodes, edges, settings, ap, ue, panels, human, cfg):
    physical_nodes = [deepcopy(n) for n in nodes if n["type"] in PHYSICAL_TYPES]
    ids = {n["id"] for n in physical_nodes}
    # Only RF edges are used by the dataset generator; visual IDs and layout
    # changes should not affect the scene hash or generated RF data.
    physical_edges = [
        {"source": e["source"], "target": e["target"],
         "sourceHandle": "rf-out", "targetHandle": "rf-in"}
        for e in edges if e["source"] in ids and e["target"] in ids
        and e.get("sourceHandle") == "rf-out" and e.get("targetHandle") == "rf-in"
    ]
    physical_edges.sort(key=lambda e: (e["source"], e["target"]))
    effective_settings = {
        "engine": cfg["engine"], "environment": cfg["environment"], "scenario": cfg["scenario"],
    }
    # Dataset seed supersedes project seed; automatic connect supersedes a
    # manually set beam. Only simulation-relevant settings are fingerprinted.
    effective_selection = {"ap": ap["id"], "ue": ue["id"], "ris": [r["id"] for r in panels]}
    if human is not None:
        effective_selection["human"] = human["id"]
    return {"nodes": physical_nodes, "edges": physical_edges,
            "settings": effective_settings, "selection": effective_selection}


def _wall_end(wall):
    return [
        _param(wall["params"], ("endX", "x2"), wall["x"] + 2, -1e4, 1e4),
        _param(wall["params"], ("endY", "y2"), wall["y"], -1e4, 1e4),
    ]


def _position(node):
    return [node[axis] for axis in "xyz"]


def _native_result(run_project, child, panel, ap, ue, index):
    child["selection"] = {"ap": ap["id"], "ue": ue["id"], "ris": panel["id"]}
    # Coincident horizontal radio/target coordinates would yield an undefined
    # azimuth even if the native textbook atan2(0, 0) returns a number.
    _require(all(math.hypot(n["x"] - panel["x"], n["y"] - panel["y"]) > 1e-9
                 for n in (ap, ue)),
             f"Sample {index}, RIS {panel['name']}: coincident XY geometry has no unique azimuth")
    _require(math.dist(_position(ap), _position(ue)) > 1e-9,
             f"Sample {index}: AP and UE must have distinct positions")
    try:
        metrics = run_project(child)["result"]
        vals = [_number(metrics[key], key) for key in
                ("snr_dB", "pwr_dBm", "beam_angle", "ris_normal_angle_deg")]
    except (ValidationError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise ValidationError(
            f"Sample {index}, RIS {panel['name']}: native connect failed: {exc}. "
            "Check radio parameters, FOV and movement bounds."
        ) from exc
    actual = metrics.get("channel_model_used")
    _require(actual in ENGINE_CODES, f"Sample {index}, RIS {panel['name']}: unknown native engine")
    reason = metrics.get("channel_model_fallback_reason")
    return vals, actual, reason, metrics.get("canvas_wall_loss_db", 0.0)


def generate_canvas_dataset(data, nodes, edges, settings, selection, run_project):
    """Return a Predictor-compatible table and immutable scene provenance.

    All coordinates are physical metres, not the schematic layout coordinates.
    No mutation is applied to the source canvas. Each RF candidate receives a
    fresh native connect invocation (with Studio's RNG lock / isolation).
    """
    start = perf_counter()
    cfg = _config(nodes, settings)
    ap, ue, panels = _candidates(nodes, edges, selection, cfg)
    generator = next(n for n in nodes if n["type"] == "dataset-generator")
    human = (_select(nodes, "human", generator["params"].get("humanName"))
             if cfg["targetSource"] == "human" else None)
    if human is not None:
        cfg["humanName"] = human["name"]
    base = human or ue
    walls = [n for n in nodes if n["type"] == "wall"]
    _require(cfg["wallMotion"] != "translate" or walls,
             "Wall translation requires at least one Wall in the canvas")
    # Match _make_network's alias order and default frequency of the first AP.
    freq_aliases = ("freqGHz", "frequencyGHz", "frequency_GHz")
    freq = _param(ap["params"], freq_aliases, 5.8, .01, 300)
    power = _param(ap["params"], ("powerDbm", "power_dBm"), 20, -100, 40)
    if cfg["frequencyMode"] == "fixed":
        first_ap = next(n for n in nodes if n["type"] == "ap")
        freq_default = _param(first_ap["params"], freq_aliases, 5.8, .01, 300)
        for panel in panels:
            actual = _param(panel["params"], freq_aliases, freq_default, .01, 300)
            _require(math.isclose(actual, freq, rel_tol=1e-9),
                     f"RIS {panel['name']} frequency must match the selected AP; "
                     "set frequencies on the canvas or select frequency sweep")
        cfg["frequencyMin"] = cfg["frequencyMax"] = freq
    if cfg["powerMode"] == "fixed":
        cfg["txPowerMin"] = cfg["txPowerMax"] = power

    scene = _make_scene(nodes, edges, settings, ap, ue, panels, human, cfg)
    candidates = [{"index": i, "id": p["id"], "name": p["name"]} for i, p in enumerate(panels)]
    columns = list(BASE_COLUMNS) + [
        f"ris{i + 1}_{suffix}" for i in range(len(panels)) for suffix in PANEL_SUFFIXES
    ]
    _require(len(columns) <= MAX_COLUMNS, "Canvas table exceeds Predictor column limit")
    rows, engine_counts, fallback_counts, fallback_by_evaluation = [], {}, {}, []
    for index, offset in enumerate(_offsets(cfg)):
        fraction = _fraction(index, cfg["samples"])
        sample_seed = (cfg["seed"] + index) % 2**32
        tx_power = _lerp((cfg["txPowerMin"], cfg["txPowerMax"]), fraction)
        frequency = _lerp((cfg["frequencyMin"], cfg["frequencyMax"]), fraction)
        dx, dy = [
            _lerp((cfg["wallOffset" + axis + "Min"], cfg["wallOffset" + axis + "Max"]), fraction)
            for axis in "XY"
        ]
        sample_nodes = deepcopy(scene["nodes"])
        lookup = {n["id"]: n for n in sample_nodes}
        tx, rx = lookup[ap["id"]], lookup[ue["id"]]
        for axis, delta in zip("xyz", offset):
            rx[axis] = base[axis] + delta
        if human is not None:
            marker = lookup[human["id"]]
            marker.update({axis: rx[axis] for axis in "xyz"})
        if cfg["powerMode"] == "sweep":
            tx["params"]["powerDbm"] = tx_power
        if cfg["frequencyMode"] == "sweep":
            for radio in [tx, *(lookup[p["id"]] for p in panels)]:
                radio["params"]["freqGHz"] = frequency
        if cfg["wallMotion"] == "translate":
            for original in walls:
                wall = lookup[original["id"]]
                end_x, end_y = _wall_end(original)
                wall["params"].update(endX=end_x + dx, endY=end_y + dy)
                wall["x"], wall["y"] = original["x"] + dx, original["y"] + dy
        child = {
            "nodes": sample_nodes, "edges": scene["edges"], "action": "connect",
            "settings": {**scene["settings"], "seed": sample_seed},
        }
        diagnostics, all_snr, all_angles = [], [], []
        for panel_index, panel in enumerate(panels):
            vals, actual, reason, metrics_wall_loss = _native_result(run_project, child, lookup[panel["id"]], tx, rx, index)
            all_snr.append(vals[0])
            all_angles.append(vals[2])
            engine_counts[actual] = engine_counts.get(actual, 0) + 1
            fallback = bool(reason) or actual != cfg["engine"]
            if fallback:
                reason = str(reason or f"Requested {cfg['engine']}; native connect used {actual}")
                fallback_counts[reason] = fallback_counts.get(reason, 0) + 1
                fallback_by_evaluation.append({
                    "sample_index": index, "ris_index": panel_index, "reason": reason,
                })
            wall_loss = _number(metrics_wall_loss, "native wall loss", 0, 1e12)
            diagnostics.extend([*_position(panel), *vals, ENGINE_CODES[actual], int(fallback), wall_loss])
        # Stable ties: lowest candidate index in sorted panel ID order.
        best = max(range(len(panels)), key=all_snr.__getitem__)
        rows.append([
            index, sample_seed, *_position(tx), *_position(rx), tx_power, frequency, dx, dy,
            best, all_angles[best], all_snr[best], *diagnostics,
        ])
    target = "beam_azimuth_deg" if len(panels) == 1 else "best_ris_index"
    task = "regression" if len(panels) == 1 else "classification"
    semantics = (
        "Absolute XY azimuth (degrees) used by native automatic-geometry connect; "
        "not an independently optimised phase/codebook angle."
        if task == "regression" else
        "Zero-based index of the independently evaluated, wired RIS with highest native SNR; "
        "ties select the lowest index (sorted by RIS ID). Not coherent multi-RIS combination."
    )
    warnings = [
        "Synthetic native RF estimates only; not proof of measured channel accuracy.",
        "Suggested inputs assume independently known UE position (or a human position estimate), RF settings and wall translation. "
        "They train a known-position surrogate, not UE-blind beam inference. Do not use post-steering SNR, power, "
        "beam angle, RIS normal or winning RIS diagnostic columns as predictors.",
        "Automatic native connect may adapt RIS orientation to satisfy its FOV; the canvas normal is not forced. "
        "This is not a codebook beam sweep or fixed mechanical orientation experiment.",
        "Candidate links use the same per-sample seed but are evaluated independently; no coherent combining, serial multi-hop, "
        "channel coupling or joint stochastic channel is modeled. Invalid geometry fails the request rather than silently dropping rows.",
        "One installation and one sampled scenario family; random row holdout does not establish generalization to new sites or real-world measurements.",
    ]
    if settings.get("beamAngle") is not None:
        warnings.append("The canvas's manually configured beamAngle is ignored: generation uses native automatic geometry.")
    if human is not None:
        warnings.append("Human mode co-locates a virtual UE with the human position plus offset. "
                        "It does not synthesize LiDAR measurements, body scattering or body attenuation.")
    if cfg["sampling"] == "grid":
        warnings.append("Grid sampling retains exact sample count by selecting evenly spaced indices of a Cartesian grid "
                        "when the requested count is not a complete grid.")
    if any(cfg[k] == mode for k, mode in (("powerMode", "sweep"), ("frequencyMode", "sweep"), ("wallMotion", "translate"))):
        warnings.append("RF sweeps and wall translations are synchronised linear schedules across samples, not a Cartesian parameter sweep.")
    if walls and cfg["engine"] == "lightris":
        warnings.append("LightRIS wall loss is the sum of native line-of-sight attenuation on AP→RIS and RIS→UE, "
                        "applied via its native extra path loss impairment; see per-panel wall loss diagnostics.")
    if cfg["engine"] == "simris":
        warnings.append("SimRIS native connect runs without strict published-geometry preflight; its stochastic channel estimates "
                        "and geometry angle are not an exhaustive beam-optimization benchmark.")
        if cfg["frequencyMin"] != cfg["frequencyMax"] or cfg["frequencyMin"] not in (28, 73):
            warnings.append("Published SimRIS examples target 28 or 73 GHz; other sampled frequencies are outside those benchmark bands.")
        if walls:
            warnings.append("SimRIS native connect does not apply explicit canvas wall attenuation; "
                            "wall positions are retained but only LightRIS evaluates these wall obstructions.")
    if fallback_counts:
        warnings.append("Some native links fell back to a different engine; inspect per-panel engine/fallback columns and reasons in provenance.")
    feature_indices = [columns.index(f) for f in FEATURES]
    distinct_features = len({tuple(row[i] for i in feature_indices) for row in rows})
    if distinct_features < len(rows):
        warnings.append("Some samples have identical suggested input features (e.g. fixed geometry/settings with different channel seeds). "
                        "Avoid splitting identical inputs across train/test as though they were independent deployments.")
    label_values = [row[columns.index(target)] for row in rows]
    if task == "classification" and len(set(label_values)) < 2:
        warnings.append("Only one RIS wins in this dataset. Classification needs at least two observed classes; "
                        "adjust scenario or variation bounds, rather than forcing balanced labels.")
    if task == "regression" and max(label_values) - min(label_values) > 180:
        warnings.append("Azimuth can cross the ±180° wrap boundary; ordinary scalar-regression error is not circular angular error.")
    if task == "regression" and len(set(label_values)) < 2:
        warnings.append("Beam azimuth is constant across samples; this dataset cannot demonstrate learning a varying target.")
    fingerprint = _fingerprint({"columns": columns, "rows": rows})
    scene_fingerprint = _fingerprint(scene)
    engine_codes = {str(v): k for k, v in ENGINE_CODES.items()}
    provenance = {
        "mode": "canvas", "parameters": cfg, "target": target, "task": task,
        "target_semantics": semantics, "suggested_features": list(FEATURES),
        "fingerprint": fingerprint, "scene": scene, "scene_fingerprint": scene_fingerprint,
        "candidates": candidates, "engine_counts": engine_counts, "engine_codes": engine_codes,
        "fallback_counts": fallback_counts, "fallback_by_evaluation": fallback_by_evaluation,
        "warnings": warnings,
    }
    result = {
        "mode": "canvas", "row_count": len(rows), "column_count": len(columns),
        "requested_samples": cfg["samples"], "target": target, "task": task,
        "target_semantics": semantics, "suggested_features": list(FEATURES),
        "fingerprint": fingerprint, "scene_fingerprint": scene_fingerprint, "candidates": candidates,
        "candidate_count": len(panels), "engine_counts": engine_counts, "engine_codes": engine_codes,
        "fallback_counts": fallback_counts, "distinct_feature_rows": distinct_features,
        "seed": cfg["seed"], "elapsed_seconds": perf_counter() - start, "warnings": warnings,
    }
    if task == "regression":
        result.update(label_min_deg=min(label_values), label_max_deg=max(label_values))
    else:
        result["class_counts"] = {str(c): label_values.count(c) for c in sorted(set(label_values))}
    return {
        "action": "dataset-generate",
        "dataset": {"schema": DATASET_SCHEMA, "columns": columns, "rows": rows,
                    "source_kind": "generated-rf", "provenance": provenance},
        "result": result,
        "warnings": warnings,
    }

"""Bounded, reproducible factorial studies over the existing Studio graph engine.

A study changes only explicitly selected scalar fields and the project seed. It
never executes user code, mutates the canvas, or invents measurement values.
"""
from copy import deepcopy
import csv
import hashlib
import io
from itertools import product
import json
import math
import re
import statistics
import sys

from app.validators import ValidationError

SCHEMA = "waveflow-experiment-v1"
MAX_FACTORS = 4
MAX_LEVELS = 8
MAX_RUNS = 32
MAX_METRICS = 8
MAX_COMPONENT_EVALUATIONS = 192
MAX_HEAVY_EVALUATIONS = 8
MAX_ROUTE_EVALUATIONS = 256
MAX_EVIDENCE_BYTES = 24_000_000
_ACTIONS = {"graph-run", "temporal-run"}


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def _object(value, label):
    _require(isinstance(value, dict), f"{label} must be an object")
    return value


def _canonical(value):
    try:
        return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValidationError("Experiment project, configuration and evidence must be finite JSON") from exc


def _numeric(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _scalar_type(value):
    if _numeric(value):
        return "number"
    if isinstance(value, str) and len(value) <= 256:
        return "text"
    if type(value) is bool:
        return "boolean"
    return None


def _parse_config(config, nodes):
    config = _object(config, "experiment_config")
    _require(set(config) <= {"action", "seeds", "factors", "metrics"}, "Unknown experiment configuration field")
    action = config.get("action", "graph-run")
    _require(isinstance(action, str) and action in _ACTIONS, "Experiment action must be graph-run or temporal-run")
    seeds = config.get("seeds")
    _require(isinstance(seeds, list) and 1 <= len(seeds) <= MAX_RUNS,
             f"Experiment requires 1–{MAX_RUNS} seeds")
    _require(all(type(seed) is int and 0 <= seed < 2**32 for seed in seeds),
             "Experiment seeds must be integers from 0 to 2^32−1")
    _require(len(set(seeds)) == len(seeds), "Experiment seeds must be distinct")
    by_id = {n["id"]: n for n in nodes}
    factors = config.get("factors", [])
    _require(isinstance(factors, list) and len(factors) <= MAX_FACTORS,
             f"Experiment supports at most {MAX_FACTORS} factors")
    parsed_factors, used_fields = [], set()
    for factor in factors:
        factor = _object(factor, "Factor")
        _require(set(factor) == {"node_id", "field", "values"}, "Factor requires node_id, field and values")
        node_id, field, values = factor["node_id"], factor["field"], factor["values"]
        _require(isinstance(node_id, str) and node_id in by_id, "Factor node_id must identify a component")
        _require(isinstance(field, str) and 1 <= len(field) <= 128, "Factor field must be bounded text")
        node = by_id[node_id]
        if field in ("x", "y", "z"):
            scalar_type = "number"
        elif field.startswith("params.") and field.count(".") == 1 and field[7:] in node["params"]:
            scalar_type = _scalar_type(node["params"][field[7:]])
            _require(scalar_type is not None, "Factor parameter must be an existing finite scalar")
        else:
            raise ValidationError("Factor field must be x, y, z or params.<existing scalar key>")
        _require((node_id, field) not in used_fields, "Factor fields must be unique per component")
        used_fields.add((node_id, field))
        _require(isinstance(values, list) and 1 <= len(values) <= MAX_LEVELS,
                 f"Each factor requires 1–{MAX_LEVELS} levels")
        _require(all(_scalar_type(value) == scalar_type for value in values),
                 "Factor values must match the existing scalar type and be finite")
        if field in ("x", "y", "z"):
            _require(all(-1e4 <= value <= 1e4 for value in values), "Factor coordinates must be within ±10000 m")
        _require(len(set(values)) == len(values), "Factor levels must be distinct")
        parsed_factors.append({"node_id": node_id, "field": field, "values": list(values)})
    metrics = config.get("metrics")
    _require(isinstance(metrics, list) and 1 <= len(metrics) <= MAX_METRICS,
             f"Experiment requires 1–{MAX_METRICS} metrics")
    parsed_metrics, used_names = [], set()
    for metric in metrics:
        metric = _object(metric, "Metric")
        _require(set(metric) == {"name", "node_id", "path"}, "Metric requires name, node_id and path")
        name, node_id, path = metric["name"], metric["node_id"], metric["path"]
        _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", name) is not None,
                 "Metric name must start with a letter and use up to 64 letters, numbers, underscores or hyphens")
        _require(name not in used_names, "Metric names must be unique")
        used_names.add(name)
        _require(isinstance(node_id, str) and node_id in by_id, "Metric node_id must identify a component")
        _require(isinstance(path, list) and 2 <= len(path) <= 16 and path[0] in ("summary", "outputs"),
                 "Metric path must start with summary or outputs and have 2–16 tokens")
        _require(all((isinstance(token, str) and 1 <= len(token) <= 128) or
                     (type(token) is int and 0 <= token <= 1_000_000) for token in path),
                 "Metric path tokens must be bounded keys or nonnegative array indices")
        parsed_metrics.append({"name": name, "node_id": node_id, "path": list(path)})
    return {"action": action, "seeds": list(seeds), "factors": parsed_factors, "metrics": parsed_metrics}


def _runtime():
    versions = {"python": sys.version.split()[0]}
    # Python 3.7 has no stdlib metadata module. A missing version is recorded,
    # rather than silently labelling different scientific runtimes identical.
    try:
        from importlib.metadata import PackageNotFoundError, version
    except ImportError:
        return {**versions, "packages": "unavailable"}
    for name in ("waveflow-sim", "numpy", "scipy", "scikit-learn", "scikit-rf"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    return versions


def _budget(nodes, edges, runs, ticks):
    from app.studio_graph import HEAVY, register_research_components
    register_research_components()
    multiplier = runs * ticks
    ue_ids = {n["id"] for n in nodes if n["type"] == "ue"}
    counts = {
        "component_evaluations": multiplier * len(nodes),
        "heavy_evaluations": multiplier * sum(n["type"] in HEAVY for n in nodes),
        "route_evaluations": multiplier * sum(e.get("target") in ue_ids
                                               and e.get("targetHandle") == "rf-in" for e in edges),
    }
    for key, maximum in (("component_evaluations", MAX_COMPONENT_EVALUATIONS),
                         ("heavy_evaluations", MAX_HEAVY_EVALUATIONS),
                         ("route_evaluations", MAX_ROUTE_EVALUATIONS)):
        _require(counts[key] <= maximum, f"Experiment exceeds {maximum} {key.replace('_', ' ')}; reduce cases, seeds or ticks")
    return counts


def _modified(snapshot, config, levels, seed):
    trial = deepcopy(snapshot)
    trial["action"] = config["action"]
    trial["settings"]["seed"] = seed
    by_id = {n["id"]: n for n in trial["nodes"]}
    for factor, value in zip(config["factors"], levels):
        node, field = by_id[factor["node_id"]], factor["field"]
        if field in ("x", "y", "z"):
            node[field] = value
        else:
            node["params"][field[7:]] = value
    return trial


def _read_metric(records, metric):
    value = records.get(metric["node_id"])
    try:
        for key in metric["path"]:
            if isinstance(value, dict) and isinstance(key, str):
                value = value[key]
            elif isinstance(value, list) and type(key) is int:
                value = value[key]
            else:
                raise KeyError(key)
    except (KeyError, IndexError) as exc:
        raise ValidationError(f"Metric {metric['name']} path does not exist in component {metric['node_id']}") from exc
    _require(_numeric(value), f"Metric {metric['name']} must resolve to a finite numeric scalar")
    return value


def _stats(values):
    try:
        mean = statistics.mean(values)
        sd = statistics.stdev(values) if len(values) > 1 else None
        se = sd / math.sqrt(len(values)) if sd is not None else None
    except (OverflowError, ValueError) as exc:
        raise ValidationError("Experiment summary overflowed; rescale the metric") from exc
    _require(_numeric(mean) and (sd is None or _numeric(sd) and _numeric(se)),
             "Experiment summary must remain finite; rescale the metric")
    return {"n": len(values), "mean": mean, "sample_sd": sd, "standard_error": se}


def _csv_cell(value):
    # Formula-like strings are inert when a CSV is opened in a spreadsheet;
    # raw factor values are preserved in JSON. Numeric negative values stay numeric.
    if isinstance(value, str) and (value.lstrip().startswith(("=", "+", "-", "@"))
                                   or value.startswith(("\t", "\r", "\n"))):
        return "'" + value
    return value


def _csv(config, rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["case_index", "seed", *(_csv_cell(f"factor:{f['node_id']}.{f['field']}")
                                             for f in config["factors"]),
                     *(f"metric:{m['name']}" for m in config["metrics"]), "graph_sha256"])
    for row in rows:
        writer.writerow([row["case_index"], row["seed"], *map(_csv_cell, row["factors"]),
                         *(row["metrics"][m["name"]] for m in config["metrics"]), row["graph_sha256"]])
    return output.getvalue()


def run_experiment(data, nodes, edges, settings, selection, run_project, json_safe):
    """Run an explicitly configured Cartesian grid, pairing seeds across cases.

    A failed trial raises with its case/seed; no incomplete grid is returned.
    For temporal runs, metrics come from the final tick only. Results retain
    extracted scalar values and executable hashes, not every child graph artifact.
    """
    config = _parse_config(data.get("experiment_config"), nodes)
    temporal = config["action"] == "temporal-run"
    temporal_config = _object(data.get("temporal_config", {}), "temporal_config") if temporal else None
    ticks = temporal_config.get("steps", 5) if temporal else 1
    _require(type(ticks) is int and 1 <= ticks <= (64 if temporal else 1), "Temporal experiment steps must be integers from 1 to 64")
    cases = 1
    for factor in config["factors"]:
        cases *= len(factor["values"])
    runs = cases * len(config["seeds"])
    _require(runs <= MAX_RUNS, f"Experiment supports at most {MAX_RUNS} total runs (Cartesian cases × seeds)")
    budget = _budget(nodes, edges, runs, ticks)
    # Retain every graph execution input (including attached data/model values),
    # but not UI layout, request-only fields or the recursive experiment config.
    snapshot = deepcopy({"nodes": nodes, "edges": edges, "settings": settings, "selection": selection,
                         **{key: data[key] for key in ("dataset", "datasets", "predictor_model", "predictor_models") if key in data}})
    if temporal:
        snapshot["temporal_config"] = deepcopy(temporal_config)
    manifest = {"project": snapshot, "config": config, "metric_semantics": "final-tick" if temporal else "single-graph-run",
                "design": "full-factorial; same requested seed list per factor combination",
                "runtime": _runtime()}
    canonical = _canonical(manifest)
    _require(len(canonical) <= MAX_EVIDENCE_BYTES, "Experiment manifest exceeds 24 MB")
    fingerprint = hashlib.sha256(canonical).hexdigest()
    warnings = ["Descriptive sample mean, sample SD and standard error (SD/√n) across requested seeds; no confidence interval or independence claim.",
                "The same seed list is paired across factor combinations; component-specific seeds or deterministic methods may ignore settings.seed.",
                "Only scalar metrics, trial configuration and execution fingerprints are retained; replay the manifest for full graph evidence. Child graph warnings are included in the exported run-level rows.",
                "Manifest SHA-256 identifies inputs and reported package versions, not the exact source revision or repeatability of measured wall-clock timings."]
    if temporal:
        warnings.append("Temporal metrics use the final tick only; adjacent tick seed streams and repeated temporal trials may overlap.")
        expanded_seeds = [(seed + tick) % 2**32 for seed in config["seeds"] for tick in range(ticks)]
        if len(expanded_seeds) != len(set(expanded_seeds)):
            warnings.append("The requested temporal seed sequences overlap; the reported standard error is descriptive, not independent-replicate uncertainty.")
    if len(config["seeds"]) == 1:
        warnings.append("A single requested seed does not estimate sample SD or standard error; both are null.")
    rows, summaries = [], []
    evidence_bytes = 0
    for case_index, levels in enumerate(product(*(factor["values"] for factor in config["factors"]))):
        case_rows = []
        for seed in config["seeds"]:
            trial = _modified(snapshot, config, levels, seed)
            try:
                child = json_safe(run_project(trial))
                evidence_bytes += len(_canonical(child))
                _require(evidence_bytes <= MAX_EVIDENCE_BYTES, "Cumulative experiment run evidence exceeds 24 MB; reduce study size")
                final = child["temporal"]["ticks"][-1] if temporal else child
                records = {record["id"]: record for record in final["graph"]["nodes"]}
                metrics = {m["name"]: _read_metric(records, m) for m in config["metrics"]}
                row = {"case_index": case_index, "seed": seed, "factors": list(levels), "metrics": metrics,
                       "graph_sha256": final["result"]["graph_sha256"]}
                if temporal:
                    row.update(temporal_sha256=child["result"]["temporal_sha256"], final_tick=final["tick"])
                notes = child.get("warnings", [])
                row["warnings"] = [note for note in notes if isinstance(note, str)] if isinstance(notes, list) else []
                if temporal:
                    for tick in child["temporal"]["ticks"]:
                        row["warnings"].extend(f"Tick {tick['tick']}: {note}"
                                               for note in tick.get("warnings", []) if isinstance(note, str))
                    del tick
                rows.append(row)
                case_rows.append(row)
                # Release child traces as soon as their scalar evidence has
                # been extracted; subsequent trial allocation is independent.
                del child, final, records
            except (ValidationError, ValueError, TypeError, KeyError, IndexError, RuntimeError, OverflowError) as exc:
                raise ValidationError(f"Experiment case {case_index}, seed {seed}: {exc}") from exc
        summaries.append({"case_index": case_index, "factors": list(levels),
                          "metrics": {metric["name"]: _stats([row["metrics"][metric["name"]] for row in case_rows])
                                      for metric in config["metrics"]}})
    result = {"action": "experiment-run",
              "result": {"cases": cases, "replicates": len(config["seeds"]), "runs": runs,
                         "metric_count": len(config["metrics"]), "manifest_sha256": fingerprint,
                         "evidence_bytes": evidence_bytes, **budget},
              "experiment": {"schema": SCHEMA, "manifest": manifest, "rows": rows,
                             "summaries": summaries, "csv": _csv(config, rows)},
              "warnings": warnings}
    _require(len(_canonical(result)) <= MAX_EVIDENCE_BYTES, "Experiment report exceeds 24 MB; reduce study size")
    return result

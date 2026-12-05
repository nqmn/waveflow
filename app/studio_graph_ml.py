"""Typed components for the Studio graph's dataset and ML workflows.

Each predictor runs an isolated native three-node ML chain. The native split,
fit, scaler, frozen artifact validation and CSI contracts remain the single
source of truth; graph preprocessing only declares the fitting strategy.
"""
from copy import deepcopy
import math
import re

import numpy as np

from app.studio_csi_sequence import is_raw_csi
from app.studio_csi_window import window_csi_sequences
from app.studio_predictor import (
    DATASET_SCHEMA, MAX_ROWS, MAX_COLUMNS, METHODS,
    _dict, _names, _number, _require,
)
from app.validators import ValidationError


def _artifact(kind, value):
    return {"kind": kind, "value": value}


def _one(inputs, port, kinds):
    vals = inputs.get(port, [])
    _require(len(vals) == 1, f"{port} requires exactly one input artifact")
    item = vals[0]
    _require(item.get("kind") in kinds,
             f"{port} expects {' or '.join(sorted(kinds))}, received {item.get('kind')}")
    return _dict(item.get("value"), f"{port} value")


def _table(dataset):
    """Validate a complete bounded tabular artifact, even without a predictor."""
    dataset = _dict(dataset, "Dataset")
    _require(dataset.get("schema") == DATASET_SCHEMA,
             f"Dataset input requires a {DATASET_SCHEMA} table")
    columns = _names(dataset.get("columns"), "Dataset columns", MAX_COLUMNS)
    rows = dataset.get("rows")
    _require(isinstance(rows, list) and 1 <= len(rows) <= MAX_ROWS,
             f"Dataset needs 1–{MAX_ROWS} rows")
    for row in rows:
        _require(isinstance(row, list) and len(row) == len(columns),
                 "Dataset rows must match column count")
        for value in row:
            _require((isinstance(value, str) and len(value) <= 1024) or
                     (isinstance(value, (int, float)) and not isinstance(value, bool)),
                     "Dataset cells must be finite numbers or bounded strings")
            if not isinstance(value, str):
                _number(value, "Dataset numeric cell")
    return dataset


def data_input(node, inputs, ctx):
    project, params = ctx["data"], node["params"]
    key = params.get("datasetKey") or node["id"]
    _require(isinstance(key, str) and len(key) <= 128, "Dataset key must be bounded text")
    datasets = project.get("datasets", {})
    _require(isinstance(datasets, dict), "Project datasets must be keyed by node ID or datasetKey")
    if key in datasets:
        dataset = datasets[key]
    elif params.get("datasetKey"):
        raise ValidationError(f"No attached dataset with key {key}")
    else:
        dataset = project.get("dataset")
    dataset = _table(dataset)
    return {"sensor-out": _artifact("dataset", dataset)}, {
        "rows": len(dataset["rows"]), "columns": dataset["columns"],
        "source": "attached-project-dataset", "dataset_key": key,
    }


def dataset_generator(node, inputs, ctx):
    """Run only this generator, retaining the physical canvas and sensor context."""
    params = node["params"]
    physical = {"ap", "ris", "ue", "wall", "human", "lidar"}
    nodes = [deepcopy(n) for n in ctx["nodes"] if n["type"] in physical] + [deepcopy(node)]
    if params.get("lidarId"):
        sensor_id = params["lidarId"]
        matching = [n for n in nodes if n["type"] == "lidar" and sensor_id in (n["id"], n["name"])]
        _require(len(matching) == 1, "Generator lidarId must identify one LiDAR")
        nodes = [n for n in nodes if n["type"] != "lidar" or n["id"] == matching[0]["id"]]
    ids = {n["id"] for n in nodes}
    edges = [deepcopy(e) for e in ctx["edges"] if e["source"] in ids and e["target"] in ids]
    selection = deepcopy(ctx["selection"])
    for kind in ("ap", "ris", "ue"):
        if params.get(kind + "Id"):
            selection[kind] = params[kind + "Id"]
    child = {"action": "dataset-generate", "nodes": nodes, "edges": edges,
             "settings": deepcopy(ctx["settings"]), "selection": selection}
    mode = params.get("mode", "ris-aware")
    output = params.get("output", "windowed")
    _require(output in ("windowed", "raw") and (output != "raw" or mode == "csi-time-series"),
             "Raw output is available only for CSI Time Series")
    run = ctx["run_project"](child)
    table = _table(run.get("raw_dataset") if output == "raw" else run.get("dataset"))
    summary = {**run.get("result", {}), "output": output, "output_rows": len(table["rows"]),
               "output_columns": len(table["columns"]), "warnings": run.get("warnings", [])}
    return {"sensor-out": _artifact("dataset", table)}, summary


def features(node, inputs, ctx):
    items = inputs.get("sensor-in", [])
    _require(items, "Preprocessing requires a wired dataset or sensor observation")
    params = node["params"]
    method = params.get("method", "standardize")
    observations = []
    warnings = []
    if all(item.get("kind") == "observations" for item in items):
        # A sensor snapshot can be passed to frozen inference, but it cannot
        # train a model by itself. There is no simulator truth/label injection.
        values = {}
        for item in items:
            obs = _dict(item["value"], "Sensor observation")
            sensor = obs.get("sensor_type")
            _require(sensor in ("lidar", "radar", "camera"), "Unsupported observation sensor type")
            prefix = obs.get("feature_prefix", sensor)
            _require(isinstance(prefix, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", prefix),
                     "Invalid observation feature prefix")
            for key, value in _dict(obs.get("features"), "Sensor features").items():
                _require(isinstance(key, str) and key and len(key) <= 110, "Invalid sensor feature name")
                name = key if key.startswith(prefix + "_") else f"{prefix}_{key}"
                _require(name not in values,
                         f"Duplicate sensor feature {name}; choose distinct featurePrefix values")
                values[name] = _number(value, "Observation " + name)
            observations.append(obs)
        table = _table({"schema": DATASET_SCHEMA, "columns": list(values), "rows": [list(values.values())],
                        "source_kind": "graph-observation",
                        "provenance": {"mode": "sensor-snapshot", "labelled": False,
                                       "observation_count": len(observations)}})
        # Reference-specific names describe the original experiment. In graph
        # mode leave observations untouched; a legacy estimator can consume the
        # raw points. Never fabricate paper-specific feature transforms.
        if method in ("cluster shape", "Aligned sensors", "3D cluster features",
                      "User coordinates", "Measured LiDAR ranges"):
            method = "none"
    else:
        table = _table(_one(inputs, "sensor-in", {"dataset"}))
        if is_raw_csi(table):
            table = window_csi_sequences(table, params.get("history", 4), params.get("horizon", 2))
            warnings = table.get("provenance", {}).get("warnings", [])
    _require(method in METHODS if isinstance(method, str) else False,
             "Preprocessing must be none, standardize or minmax")
    value = {"dataset": table, "method": method}
    if observations:
        value["observations"] = observations
    return {"ml-out": _artifact("features", value)}, {
        "rows": len(table["rows"]), "columns": table["columns"],
        "preprocessing": method, "observation_count": len(observations),
        "fit_scope": "Deferred to the predictor's training split or frozen artifact; no global scaling",
        "warnings": warnings,
    }


def _attached_model(node, ctx):
    model_map = ctx["data"].get("predictor_models", {})
    _require(isinstance(model_map, dict), "Predictor models must be keyed by predictor node ID")
    if node["id"] in model_map:
        return model_map[node["id"]]
    legacy_model = ctx["data"].get("predictor_model")
    if legacy_model is not None:
        count = sum(n["type"] == "ml-predictor" for n in ctx["nodes"])
        _require(count == 1,
                 "For multiple predictors, attach frozen models in predictor_models keyed by node ID")
    return legacy_model


def ml_predictor(node, inputs, ctx):
    prepared = _one(inputs, "ml-in", {"features"})
    table = _table(prepared.get("dataset"))
    params = node["params"]
    mode = params.get("mode", "auto")
    _require(mode in ("auto", "train", "predict"), "Predictor mode must be auto, train or predict")
    model = None if mode == "train" else _attached_model(node, ctx)
    if mode == "predict":
        _require(model is not None, "Predict mode requires an attached frozen model")
    training = model is None
    action = "ml-train" if training else "ml-predict"
    # The persisted native service requires exactly one connected source,
    # feature block and predictor. Construct only that chain, rather than
    # passing sibling predictors, sensors or RF graph edges to its validator.
    source = _native_node("graph-data", "data-input")
    prep = _native_node("graph-prep", "features", {"method": prepared.get("method", "standardize")})
    predictor = _native_node("graph-predictor", "ml-predictor", deepcopy(params))
    nodes = [source, prep, predictor]
    edges = [_native_edge(source, prep, "sensor"), _native_edge(prep, predictor, "ml")]
    child = {"action": action, "nodes": nodes, "edges": edges, "dataset": table,
             "settings": deepcopy(ctx["settings"])}
    if not training:
        child["predictor_model"] = model
    # Native validator/runner enforces the split, CSI ordering, feature naming
    # and exact model contract; there is no local estimator implementation.
    run = ctx["run_project"](child)
    result = dict(run["result"])
    result["graph_mode"] = mode
    result["execution"] = "held-out-training" if training else "frozen-inference"
    result["warnings"] = run.get("warnings", [])
    return {"control-out": _artifact("prediction", run)}, result


def _native_node(ident, kind, params=None):
    return {"id": ident, "name": ident, "type": kind, "params": params or {},
            "x": 0., "y": 0., "z": 0.}


def _native_edge(a, b, domain):
    return {"id": a["id"] + "-" + b["id"], "source": a["id"], "target": b["id"],
            "sourceHandle": domain + "-out", "targetHandle": domain + "-in"}


def legacy_ml(node, inputs, ctx):
    prepared = _one(inputs, "ml-in", {"features"})
    model_name = node["params"].get("model", "reference")
    _require(isinstance(model_name, str), "Reference ML model must be text")
    aliases = {"reference", "deterministic learned model", "synthetic-lidar-detector"}
    geometric = {"Geometric LiDAR prior", "geometric-lidar-prior"}
    _require(model_name in aliases | geometric,
             f"Model {model_name!r} is specific to its reference experiment. "
             "Run the original template action, or use a generic ML Predictor.")
    lidars = [obs for obs in prepared.get("observations", []) if obs.get("sensor_type") == "lidar"]
    _require(len(lidars) == 1, "Position estimation requires exactly one LiDAR observation")
    lidar = lidars[0]
    raw = _dict(lidar.get("raw"), "LiDAR raw observation")
    provenance = _dict(lidar.get("provenance"), "LiDAR provenance")
    _require(provenance.get("mode") == "synthetic",
             "Standalone LiDAR position estimators are validated for synthetic observations only")
    if model_name in geometric:
        _require(provenance.get("association") == "known-target",
                 "Geometric LiDAR prior requires explicit known-target association; clutter centroid is not a target estimate")
        observed = lidar["features"]
        prefix = lidar.get("feature_prefix", "lidar")
        x_key, y_key = prefix + "_centroid_x_m", prefix + "_centroid_y_m"
        _require(x_key in observed and y_key in observed,
                 "Associated LiDAR observation has no target return")
        value = {"detected": True,
                 "x_m": _number(observed[x_key], "LiDAR centroid X"),
                 "y_m": _number(observed[y_key], "LiDAR centroid Y"),
                 "estimator": "known-associated synthetic LiDAR centroid",
                 "association": "known-target", "model": "geometric-lidar-prior"}
    else:
        _require(provenance.get("association") != "known-target",
                 "Synthetic learned detector expects an unassociated point cloud including clutter")
        points = raw.get("points_xyz_m")
        _require(isinstance(points, list) and len(points) <= 10000
                 and all(isinstance(p, list) and len(p) == 3 for p in points),
                 "Invalid or oversized LiDAR point cloud")
        points = np.array([[_number(v, "LiDAR point", -10000., 10000.) for v in p] for p in points],
                          dtype=float).reshape(-1, 3)
        sensor = raw.get("sensor_xyz_m")
        _require(isinstance(sensor, list) and len(sensor) == 3, "LiDAR sensor location is missing")
        sensor = np.array([_number(x, "LiDAR sensor coordinate", -10000, 10000) for x in sensor])
        ground = _number(raw.get("ground_z_m"), "Ground plane", -10000, 10000)
        radius = _number(raw.get("max_range_m"), "LiDAR range", 2, 80)
        noise = _number(raw.get("noise_std_m"), "LiDAR noise", 0, 1)
        seed = _number(raw.get("seed", 42), "LiDAR model seed", 0, 2**32 - 1, True)
        from app.studio_sensing import _train_detector, _detect
        model, evidence = _train_detector(sensor, ground, radius, noise, seed)
        detection = _detect(points, model, ground)
        value = {"detected": detection is not None, "model": "synthetic-lidar-detector",
                 "estimator": evidence["estimator"],
                 "training_digest_sha256": evidence["training_digest_sha256"],
                 "training_scenes": len(evidence["train_scene_ids"]),
                 "calibration_scenes": len(evidence["calibration_examples"]),
                 "scope": "Independent synthetic training/calibration; single supplied point cloud, not paper benchmark"}
        if detection is not None:
            value.update(x_m=float(detection["center"][0]), y_m=float(detection["center"][1]),
                         score=float(detection["score"]))
    return {"control-out": _artifact("position-estimate", value)}, value


def prediction_output(node, inputs, ctx):
    value = _one(inputs, "control-in", {"prediction", "position-estimate", "beam-command"})
    kind = inputs["control-in"][0]["kind"]
    if kind != "prediction":
        return {}, {"artifact_kind": kind, "value": value}
    result = _dict(value.get("result"), "Prediction result")
    rows = value.get("rows")
    _require(isinstance(rows, list), "Prediction rows are missing")
    return {}, {"prediction_count": len(rows), "targets": result.get("targets", []),
                "task": result.get("task"), "model_sha256": result.get("model_sha256"),
                "preview": rows[:10]}


def _controller_ris(node, ctx):
    params = node["params"]
    wired = {e["target"] for e in ctx["edges"] if e["source"] == node["id"]
             and e.get("sourceHandle") == "control-out" and e.get("targetHandle") == "control-in"}
    candidates = [n for n in ctx["nodes"] if n["type"] == "ris"]
    rid = params.get("risId")
    if rid:
        matches = [n for n in candidates if rid in (n["id"], n["name"])]
        _require(len(matches) == 1, "Controller risId must identify one existing RIS")
        _require(not any(n["id"] in wired and n["id"] != matches[0]["id"] for n in candidates),
                 "Position controller cannot send a RIS-relative azimuth to a different RIS")
    else:
        matches = [n for n in candidates if n["id"] in wired]
        _require(len(matches) == 1, "Position controller requires exactly one wired RIS or explicit risId")
    return matches[0]


def controller(node, inputs, ctx):
    policy = node["params"].get("policy", "adaptive")
    params = node["params"]
    destination = None
    if policy == "predicted-azimuth":
        prediction = _one(inputs, "control-in", {"prediction"})
        result = _dict(prediction.get("result"), "Prediction result")
        _require(result.get("task") == "regression", "Predicted azimuth requires regression, not beam class IDs")
        targets = result.get("targets", [])
        _require(isinstance(targets, list) and targets, "Predicted azimuth target is missing")
        target = params.get("target") or (targets[0] if len(targets) == 1 else None)
        _require(target in targets, "Select an explicit predictor target for predicted azimuth")
        _require(target != "best_angle" and not target.startswith("future_")
                 and not target.endswith("_index"),
                 "Target is a local deflection, class index or complex channel, not absolute azimuth")
        row_index = _number(params.get("predictionRow", 0), "Prediction row", 0, MAX_ROWS - 1, True)
        matches = [row for row in prediction.get("rows", []) if row.get("row_index") == row_index]
        _require(len(matches) == 1,
                 "Prediction row does not exist (training runs expose only held-out rows)")
        angle = matches[0]["prediction"]
        if isinstance(angle, list):
            _require(len(angle) == len(targets), "Prediction output dimensions do not match targets")
            angle = angle[targets.index(target)]
        angle = _number(angle, "Predicted absolute azimuth (deg)", -360, 360)
        source = {"policy": policy, "target": target, "prediction_row": row_index,
                  "prediction_execution": prediction.get("action")}
        if params.get("risId"):
            destination = _controller_ris(node, ctx)["id"]
    elif policy in ("position-azimuth", "adaptive", "RIS candidate ranking"):
        position = _one(inputs, "control-in", {"position-estimate"})
        _require(position.get("detected") is True, "No position estimate; cannot issue a beam command")
        ris = _controller_ris(node, ctx)
        dx = _number(position.get("x_m"), "Position X") - ris["x"]
        dy = _number(position.get("y_m"), "Position Y") - ris["y"]
        _require(math.hypot(dx, dy) > 1e-12, "Estimated target coincides with the RIS in XY")
        angle = math.degrees(math.atan2(dy, dx))
        destination = ris["id"]
        source = {"policy": "position-azimuth", "ris_id": ris["id"], "estimator": position.get("estimator")}
    else:
        raise ValidationError(f"Controller policy {policy!r} is not a generic azimuth adapter; "
                              "use the original reference action or a supported controller policy")
    value = {"azimuth_deg": (angle + 180.0) % 360.0 - 180.0,
             "angle_reference": "absolute azimuth from RIS +X in degrees",
             "source": source}
    if destination is not None:
        value["ris_id"] = destination
    return {"control-out": _artifact("beam-command", value)}, value


HANDLERS = {
    "data-input": data_input, "dataset-generator": dataset_generator,
    "features": features, "ml-predictor": ml_predictor,
    "ml": legacy_ml, "prediction-output": prediction_output, "controller": controller,
}

"""Reusable, bounded conversion from ordered complex CSI frames to lag rows.

The schema uses fixed 1e6-scaled complex coefficients represented by real and
imaginary columns. No train/test choice is made here: the generic ML Predictor
performs trajectory-disjoint or purged chronological splitting before fitting.
"""
from copy import deepcopy
from hashlib import sha256
import math
import re

from app.studio_predictor import (
    DATASET_SCHEMA, MAX_ROWS, MAX_COLUMNS, MAX_FEATURES, MAX_TARGETS,
    _canonical, _number, _require,
)

CSI_SCALE = 1e6
_ID_COLUMNS = ("trajectory_id", "step", "time_s")
_LIDAR_COLUMNS = ("lidar_x_m", "lidar_y_m")
_CSI_COLUMN = re.compile(r"csi_([A-Za-z][A-Za-z0-9_]{0,23})_(re|im)\Z")


def _fingerprint(columns, rows):
    return sha256(_canonical({"columns": columns, "rows": rows})).hexdigest()


def window_csi_sequences(raw_dataset, history=4, horizon=2):
    """Build causal history windows within ordered trajectories, never across them.

    Raw input rows contain one frame per step on a shared uniform time grid.
    Observed CSI/sensor input is assumed available by its recorded timestamp;
    the future target is a later frame of the supplied series. This transformation
    does not authenticate measured CSI or correct missing/irregular observations.
    """
    history = _number(history, "history", 1, 16, integer=True)
    horizon = _number(horizon, "horizon", 1, 32, integer=True)
    _require(isinstance(raw_dataset, dict) and raw_dataset.get("schema") == DATASET_SCHEMA,
             "Raw CSI requires a waveflow-ml-v1 table")
    columns, rows = raw_dataset.get("columns"), raw_dataset.get("rows")
    _require(isinstance(columns, list) and 5 <= len(columns) <= MAX_COLUMNS
             and all(isinstance(c, str) for c in columns) and len(set(columns)) == len(columns),
             "Raw CSI column names must be unique")
    _require(all(c in columns for c in _ID_COLUMNS), "Raw CSI requires trajectory_id, step, time_s")
    channel_parts = {}
    for c in columns:
        match = _CSI_COLUMN.fullmatch(c)
        if match:
            channel_parts.setdefault(match[1], set()).add(match[2])
        else:
            _require(c in (*_ID_COLUMNS, *_LIDAR_COLUMNS), f"Unsupported raw CSI column: {c}")
    _require(1 <= len(channel_parts) <= MAX_TARGETS // 2
             and all(parts == {"re", "im"} for parts in channel_parts.values()),
             "Raw CSI needs 1–4 complete complex channel pairs")
    lidar = all(c in columns for c in _LIDAR_COLUMNS)
    _require(lidar or not any(c in columns for c in _LIDAR_COLUMNS),
             "LiDAR position columns must be supplied as an X/Y pair")
    channels = list(channel_parts)
    features = [f"lag{lag}_{name}_{part}" for lag in range(history)
                for name in channels for part in ("re", "im")]
    if lidar:
        features += list(_LIDAR_COLUMNS)
    targets = [f"future_{name}_{part}" for name in channels for part in ("re", "im")]
    output_columns = ["trajectory_id", "anchor_step", "target_step", "time_s", "target_time_s",
                      *features, *targets]
    _require(len(features) <= MAX_FEATURES and len(output_columns) <= MAX_COLUMNS,
             "CSI history × complex channels exceeds Predictor feature/column limits")
    _require(isinstance(rows, list) and history + horizon <= len(rows) <= MAX_ROWS,
             f"Raw CSI needs {history + horizon}–{MAX_ROWS} frames")
    idx = {c: i for i, c in enumerate(columns)}
    episodes, normalized, seen = [], [], set()
    dt = None
    for row in rows:
        _require(isinstance(row, list) and len(row) == len(columns),
                 "Raw CSI rows must match the column schema")
        values = [_number(v, c) for c, v in zip(columns, row)]
        trajectory = _number(values[idx["trajectory_id"]], "trajectory_id", 0, 2**32-1, integer=True)
        step = _number(values[idx["step"]], "step", 0, 2**32-1, integer=True)
        time = _number(values[idx["time_s"]], "time_s", 0, 1e9)
        values[idx["trajectory_id"]], values[idx["step"]] = trajectory, step
        normalized.append(values)
        if not episodes or episodes[-1][0] != trajectory:
            _require(trajectory not in seen, "Raw CSI trajectory frames must be contiguous, not interleaved")
            _require(step == 0 and abs(time) <= 1e-12,
                     "Raw CSI trajectories must start at step 0 and relative time_s 0")
            seen.add(trajectory)
            episodes.append((trajectory, []))
        episode = episodes[-1][1]
        if episode:
            previous = episode[-1]
            _require(step == previous[idx["step"]] + 1, "Raw CSI steps must be contiguous and strictly increasing")
            delta = time - previous[idx["time_s"]]
            _require(delta > 0, "Raw CSI time_s must be strictly increasing")
            if dt is None:
                dt = delta
            _require(math.isclose(delta, dt, rel_tol=1e-7, abs_tol=1e-12),
                     "Raw CSI requires a common uniform time step")
        episode.append(values)
    output_rows = []
    csi_indices = [idx[f"csi_{name}_{part}"] for name in channels for part in ("re", "im")]
    for trajectory, episode in episodes:
        _require(len(episode) >= history + horizon,
                 f"Trajectory {trajectory} is too short for the requested history and horizon")
        for i in range(history-1, len(episode)-horizon):
            current, future = episode[i], episode[i+horizon]
            lag_values = [episode[i-lag][j] for lag in range(history) for j in csi_indices]
            if lidar:
                lag_values += [current[idx[c]] for c in _LIDAR_COLUMNS]
            output_rows.append([
                trajectory, current[idx["step"]], future[idx["step"]],
                current[idx["time_s"]], future[idx["time_s"]],
                *lag_values, *(future[j] for j in csi_indices),
            ])
    _require(dt is not None, "Raw CSI requires at least two frames per trajectory")
    original = raw_dataset.get("provenance", {})
    _require(isinstance(original, dict), "Raw CSI provenance must be an object")
    _require(original.get("csi_scale", CSI_SCALE) == CSI_SCALE,
             "Raw CSI contract uses fixed 1e6 scaling; convert external coefficients explicitly")
    if "channels" in original:
        _require(original["channels"] == channels, "Raw CSI provenance channel order differs from columns")
    provenance = deepcopy(original)
    parameters = provenance.get("parameters", {})
    _require(isinstance(parameters, dict), "Raw CSI generation parameters must be an object")
    provenance.update(
        mode="csi-time-series", parameters={**parameters, "history": history, "horizon": horizon},
        channels=channels, csi_scale=CSI_SCALE, history=history, horizon=horizon,
        dt_s=dt, trajectory_count=len(episodes), raw_row_count=len(rows),
        raw_fingerprint=_fingerprint(columns, normalized),
        fingerprint=_fingerprint(output_columns, output_rows),
        suggested_features=features, suggested_targets=targets,
        target=targets[0], task="regression",
        target_semantics="Future complex CSI real/imaginary components, scaled by 1e6; lag0 is the current observation.",
    )
    warnings = provenance.get("warnings", [])
    _require(isinstance(warnings, list) and all(isinstance(w, str) for w in warnings),
             "Raw CSI warnings must be strings")
    provenance["warnings"] = [*warnings,
        "History windows contain only observations at/before the anchor. Targets are later frames within the same trajectory.",
        "Use trajectory-disjoint or purged chronological evaluation, never random overlapping-window holdout.",
    ]
    generated = raw_dataset.get("source_kind") == "generated-csi-raw"
    if not generated:
        provenance["warnings"].append(
            "Imported raw CSI is user-supplied; units, timestamps and measurement authenticity are not independently verified."
        )
    return {"schema": DATASET_SCHEMA, "columns": output_columns, "rows": output_rows,
            "source_kind": "generated-csi" if generated else "prepared-csi",
            "provenance": provenance}


def prepare_csi_project(data, nodes, edges):
    """Apply the existing wired Preprocessing node's sequence parameters."""
    sources = [n for n in nodes if n["type"] in ("data-input", "dataset-generator")]
    features = [n for n in nodes if n["type"] == "features"]
    _require(len(sources) == len(features) == 1,
             "CSI sequence preparation needs one data source and one Preprocessing node")
    wire = (sources[0]["id"], features[0]["id"])
    _require(any((e["source"], e["target"]) == wire and
                 e.get("sourceHandle") == "sensor-out" and e.get("targetHandle") == "sensor-in"
                 for e in edges), "Wire the dataset source to Preprocessing using sensor ports")
    params = features[0]["params"]
    dataset = window_csi_sequences(data.get("dataset"), params.get("history", 4), params.get("horizon", 2))
    p = dataset["provenance"]
    return {"action": "csi-window", "dataset": dataset, "raw_dataset": data["dataset"],
            "result": {"mode": p["mode"], "row_count": len(dataset["rows"]),
                       "column_count": len(dataset["columns"]), "history": p["history"],
                       "horizon": p["horizon"], "trajectory_count": p["trajectory_count"],
                       "dt_s": p["dt_s"], "fingerprint": p["fingerprint"]},
            "warnings": p["warnings"]}

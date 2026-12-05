"""Leakage-aware validation and evaluation for bounded CSI forecast tables.

The wide tabular representation uses lag0=current CSI, earlier lags, and
future targets. No timestamp or trajectory identifier is a model feature.
This module does not generate, authenticate, or impute measurements.
"""
from dataclasses import dataclass
import math
import re

import numpy as np

from app.validators import ValidationError


CSI_SCALE = 1e6
TIME_COLUMNS = {"trajectory_id", "anchor_step", "target_step", "time_s", "target_time_s"}
LAG = re.compile(r"lag(0|[1-9][0-9]*)_([A-Za-z0-9_]+)_(re|im)", re.ASCII)
FUTURE = re.compile(r"future_([A-Za-z0-9_]+)_(re|im)", re.ASCII)
RAW_CSI = re.compile(r"csi_([A-Za-z0-9_]+)_(re|im)", re.ASCII)
LIDAR = {"lidar_x_m", "lidar_y_m"}


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def _metadata(dataset):
    provenance = dataset.get("provenance")
    return provenance if isinstance(provenance, dict) else {}


def is_raw_csi(dataset):
    cols = dataset.get("columns")
    if dataset.get("source_kind") == "generated-csi-raw" or _metadata(dataset).get("mode") == "csi-time-series-raw":
        return True
    return (isinstance(cols, list) and all(isinstance(c, str) for c in cols)
            and "trajectory_id" in cols and "step" in cols and "time_s" in cols
            and any(RAW_CSI.fullmatch(c) for c in cols)
            and not any(LAG.fullmatch(c) for c in cols))


def is_csi_sequence(dataset):
    cols = dataset["columns"]
    # Generated provenance marks explicit CSI data; CSV import can be detected
    # by its structural naming convention without trusting imported provenance.
    return (dataset.get("source_kind") == "generated-csi"
            or _metadata(dataset).get("mode") == "csi-time-series"
            or (any(LAG.fullmatch(c) for c in cols)
                and (bool(TIME_COLUMNS.intersection(cols)) or any(FUTURE.fullmatch(c) for c in cols))))


@dataclass
class Sequence:
    groups: np.ndarray
    anchors: np.ndarray
    targets: np.ndarray
    history: int
    horizon: int
    dt_s: float
    channels: list
    index: dict

    @property
    def contract(self):
        return {"history": self.history, "horizon": self.horizon,
                "dt_s": self.dt_s, "csi_scale": CSI_SCALE, "channels": self.channels}


def validate_sequence(dataset, cfg, training, number):
    """Validate schema, row ordering, sample grid and reused history frames.

    Labels are kept separate from observed history: measured samples could be
    noisy while future supervision is clean. We do not authenticate the data.
    """
    cols, rows = dataset["columns"], dataset["rows"]
    index = {name: i for i, name in enumerate(cols)}
    _require(TIME_COLUMNS <= set(cols),
             "CSI sequence requires trajectory_id, anchor_step, target_step, time_s and target_time_s")
    _require(cfg["task"] == "regression", "CSI forecasting requires regression")
    _require(cfg["groupColumn"] in {"", "trajectory_id"}, "CSI groupColumn must be trajectory_id or empty")
    lag_map, future_map = {}, {}
    for name in cols:
        lag = LAG.fullmatch(name)
        future = FUTURE.fullmatch(name)
        if lag:
            level, channel, component = lag.groups()
            lag_map[(int(level), channel, component)] = name
        elif future:
            future_map[future.groups()] = name
    _require(bool(lag_map), "CSI sequence requires complete lag0 real/imaginary pairs")
    levels = sorted({key[0] for key in lag_map})
    history = len(levels)
    channels = sorted({key[1] for key in lag_map})
    _require(1 <= history <= 16 and levels == list(range(history)),
             "CSI history must have contiguous lag levels starting at lag0")
    _require(1 <= len(channels) <= 4, "CSI sequence supports at most four complex channels")
    expected_lags = {(level, channel, component) for level in levels
                     for channel in channels for component in ("re", "im")}
    expected_future = {(channel, component) for channel in channels for component in ("re", "im")}
    _require(set(lag_map) == expected_lags,
             "CSI sequence requires every lag level to have real/imaginary pairs for the same channels")
    _require((not future_map and not training) or set(future_map) == expected_future,
             "CSI training needs complete future real/imaginary pairs for all lag channels; inference may omit all targets")
    allowed_features = set(lag_map.values()) | LIDAR
    _require(set(cfg["features"]) <= allowed_features,
             "CSI features must be history lags or observed LiDAR coordinates; future labels and temporal identifiers leak information")
    _require(set(cfg["targets"]) <= {f"future_{ch}_{part}" for ch, part in expected_future},
             "CSI targets must be future channel components")
    _require(not LIDAR.intersection(cols) or LIDAR <= set(cols),
             "CSI LiDAR data requires both observed lidar_x_m and lidar_y_m")
    meta = _metadata(dataset)
    _require(number(meta.get("csi_scale", CSI_SCALE), "CSI scale") == CSI_SCALE,
             "CSI sequence uses the fixed channel scale of 1e6")
    groups = np.asarray([number(r[index["trajectory_id"]], "CSI trajectory ID", 0, 10**12, integer=True)
                         for r in rows], dtype=np.int64)
    anchors = np.asarray([number(r[index["anchor_step"]], "CSI anchor step", history-1, 10**9, integer=True)
                          for r in rows], dtype=np.int64)
    targets = np.asarray([number(r[index["target_step"]], "CSI target step", history, 10**9, integer=True)
                          for r in rows], dtype=np.int64)
    times = np.asarray([number(r[index["time_s"]], "CSI time", 0) for r in rows])
    target_times = np.asarray([number(r[index["target_time_s"]], "CSI target time", 0) for r in rows])
    horizons = targets - anchors
    horizon = int(horizons[0])
    _require(horizon > 0 and (horizons == horizon).all(), "CSI forecast horizon must be a fixed positive number of steps")
    # Offset-free grid: infer dt from a positive target step without
    # subtracting nearly equal large timestamps (catastrophic cancellation).
    dt_s = float(target_times[0] / targets[0])
    _require(math.isfinite(dt_s) and dt_s > 0
             and np.allclose(times, anchors * dt_s, atol=dt_s * 1e-8, rtol=1e-12)
             and np.allclose(target_times, targets * dt_s, atol=dt_s * 1e-8, rtol=1e-12),
             "CSI sequence must use a consistent positive time grid (time_s=step*dt)")
    # History values are observations: a repeated physical frame must remain
    # identical each time it appears in an overlapping input window.
    lag_cols = [[index[lag_map[(level, ch, part)]] for ch in channels for part in ("re", "im")]
                for level in levels]
    history_frames = {}
    last_anchor = {}
    label_cols = ([index[future_map[(ch, part)]] for ch in channels for part in ("re", "im")]
                  if future_map else [])
    for i, row in enumerate(rows):
        group, anchor, target = int(groups[i]), int(anchors[i]), int(targets[i])
        _require(anchor > last_anchor.get(group, -1),
                 "CSI rows must have strictly increasing, unique anchors within each trajectory")
        last_anchor[group] = anchor
        for level, cols_at_lag in enumerate(lag_cols):
            values = tuple(number(row[col], "CSI lag sample") for col in cols_at_lag)
            key = (group, anchor - level)
            existing = history_frames.setdefault(key, values)
            _require(existing == values or np.allclose(existing, values, atol=1e-12, rtol=1e-10),
                     "CSI history is inconsistent across overlapping windows")
        if label_cols:
            # Validate all labels even if the user selects only a subset.
            for col in label_cols:
                number(row[col], "CSI future sample")
        if LIDAR <= set(cols):
            for col in LIDAR:
                number(row[index[col]], "Observed LiDAR coordinate")
    # Metadata is explanatory, not the authority for leakage checks. It may
    # be stripped during CSV export; contradictory supplied metadata fails.
    params = meta.get("parameters", {})
    if isinstance(params, dict):
        for key, observed in (("history", history), ("horizon", horizon), ("dtMs", dt_s * 1000)):
            if key in params:
                supplied = number(params[key], f"CSI provenance {key}")
                _require(math.isclose(supplied, observed, rel_tol=1e-8, abs_tol=1e-10),
                         f"CSI provenance {key} disagrees with the table")
    return Sequence(groups, anchors, targets, history, horizon, dt_s, channels, index)


def validate_model_contract(sequence, model):
    """Prevent a frozen model trained for one lead time from silently changing it."""
    supplied = model.get("csi_sequence")
    expected = sequence.contract
    _require(isinstance(supplied, dict) and set(supplied) == set(expected),
             "Frozen CSI model must include its sequence contract")
    for name in ("history", "horizon", "csi_scale", "channels"):
        _require(not isinstance(supplied[name], bool) and supplied[name] == expected[name],
                 f"Frozen CSI model {name} does not match dataset")
    dt = supplied["dt_s"]
    _require(isinstance(dt, (int, float)) and not isinstance(dt, bool)
             and math.isfinite(dt) and math.isclose(dt, expected["dt_s"], rel_tol=1e-8, abs_tol=1e-12),
             "Frozen CSI model sampling interval does not match dataset")


def split_sequence(x, y, sequence, cfg, group_split):
    """Evaluate on unseen trajectories or future disjoint windows.

    A chronological split purges the boundary using the entire row interval
    [anchor-history+1, target]. This conservative interval rule also removes
    the forecast-gap frames, not just the values actually presented to ML.
    """
    groups = sequence.groups
    unique = np.unique(groups)
    mode = cfg["splitMode"]
    if mode == "auto":
        mode = "group" if len(unique) >= 2 else "chronological"
    if mode == "group":
        _require(len(unique) >= 2, "CSI trajectory holdout requires at least two distinct trajectories")
        train, test, _, group_overlap, feature_overlap = group_split(x, y, groups, cfg)
        purged = np.asarray([], dtype=int)
        strategy = "csi-trajectory-holdout"
    else:
        train_list, test_list, purged_list = [], [], []
        for group in unique:
            indices = np.flatnonzero(groups == group)
            n_test = max(1, math.ceil(len(indices) * cfg["testFraction"]))
            held = indices[-n_test:]
            cutoff = int(sequence.anchors[held[0]]) - (sequence.history - 1)
            candidates = indices[:-n_test]
            keep = sequence.targets[candidates] < cutoff
            first = candidates[keep]
            _require(len(first) >= 1,
                     "CSI chronological split needs more samples per trajectory after purging overlapping forecast windows")
            train_list.extend(first.tolist())
            test_list.extend(held.tolist())
            purged_list.extend(candidates[~keep].tolist())
        train, test, purged = (np.asarray(sorted(values), dtype=int)
                               for values in (train_list, test_list, purged_list))
        _require(len(train) >= 4 and len(test) >= 1,
                 "CSI chronological split must leave at least four training rows and one test row after purging")
        _, feature_group = np.unique(x, axis=0, return_inverse=True)
        feature_group = feature_group.reshape(-1)
        feature_overlap = len(set(feature_group[train]).intersection(feature_group[test]))
        group_overlap = len(set(groups[train]).intersection(groups[test]))
        # Independence here is frame/time independence; identical-valued
        # observed CSI on a genuinely stationary channel is still valid.
        strategy = "csi-chronological-purged"
    # Verify the split itself rather than assuming indices from a splitter.
    for group in set(groups[train]).intersection(groups[test]):
        before = train[groups[train] == group]
        after = test[groups[test] == group]
        _require(int(sequence.targets[before].max()) < int(sequence.anchors[after].min()) - (sequence.history - 1),
                 "CSI training/test windows overlap")
    _require(not set(train).intersection(test), "CSI train/test indices overlap")
    details = {**sequence.contract, "split_mode": mode, "purged_rows": len(purged),
               "window_overlap": 0}
    return train, test, strategy, group_overlap, feature_overlap, purged, details


def _normalized_error(actual, predicted):
    power = float(np.sum(actual ** 2))
    squared_error = float(np.sum((actual - predicted) ** 2))
    nmse = squared_error / power if power > 0 else None
    # No invented epsilon: perfect prediction has -infinity dB and
    # zero-power truth has undefined NMSE; JSON represents those as null.
    nmse_db = 10 * (math.log10(squared_error) - math.log10(power)) if power > 0 and squared_error > 0 else None
    return nmse if nmse is None or math.isfinite(nmse) else None, nmse_db


def csi_scores(sequence, dataset, cfg, index, actual, prediction, number):
    """Score forecast and latest-sample persistence on identical held-out rows."""
    if actual is None:
        return {}
    rows = dataset["rows"]
    target_names = cfg["targets"]
    current = np.asarray([[number(rows[i][sequence.index["lag0_" + target[len("future_"):]]],
                                  "CSI persistence sample") for target in target_names] for i in index])
    nmse, nmse_db = _normalized_error(actual, prediction)
    persistence_nmse, persistence_nmse_db = _normalized_error(actual, current)
    results = {"nmse": nmse, "nmse_db": nmse_db,
               "persistence_nmse": persistence_nmse, "persistence_nmse_db": persistence_nmse_db}
    pairs = {}
    for ch in sequence.channels:
        re_name, im_name = f"future_{ch}_re", f"future_{ch}_im"
        if re_name in target_names and im_name in target_names:
            pair = [target_names.index(re_name), target_names.index(im_name)]
            truth, estimate, last = actual[:, pair], prediction[:, pair], current[:, pair]
            ch_nmse, ch_nmse_db = _normalized_error(truth, estimate)
            bl_nmse, bl_nmse_db = _normalized_error(truth, last)
            rmse = float(np.sqrt(np.mean(np.sum((truth - estimate) ** 2, axis=1))))
            bl_rmse = float(np.sqrt(np.mean(np.sum((truth - last) ** 2, axis=1))))
            pairs[ch] = {"nmse": ch_nmse, "nmse_db": ch_nmse_db,
                         "persistence_nmse": bl_nmse, "persistence_nmse_db": bl_nmse_db,
                         "complex_rmse": rmse, "complex_rmse_physical": rmse / CSI_SCALE,
                         "persistence_complex_rmse": bl_rmse,
                         "persistence_complex_rmse_physical": bl_rmse / CSI_SCALE}
    results["per_channel"] = pairs
    if pairs and len(pairs) * 2 == len(target_names):
        complex_count = len(index) * len(pairs)
        rmse = float(np.sqrt(np.sum((actual - prediction) ** 2) / complex_count))
        bl_rmse = float(np.sqrt(np.sum((actual - current) ** 2) / complex_count))
        results.update({"complex_rmse": rmse, "complex_rmse_physical": rmse / CSI_SCALE,
                        "persistence_complex_rmse": bl_rmse,
                        "persistence_complex_rmse_physical": bl_rmse / CSI_SCALE})
    return results

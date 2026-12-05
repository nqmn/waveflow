"""Reproducible forecasting references on the generic CSI generator/predictor.

All decisions are formed from predicted or stale CSI, then evaluated against
held-out future channel targets. The perfect-CSI oracle uses exactly the same
action space as the other policies. This is an idealized native-SimRIS-LOS
temporal experiment; it neither actuates hardware nor reconstructs a paper.
"""
from copy import deepcopy
from hashlib import sha256
from itertools import product
import math

import numpy as np

from app.validators import ValidationError
from app.studio_predictor import _canonical


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def _group_codebook(group_count, bits):
    """Enumerate the common phase code per group, not per-element phase search."""
    _require(2 <= group_count <= 3 and bits in (1, 2),
             "Predictive group phase reference supports 2–3 groups and 1–2 phase bits")
    indices = np.array(list(product(range(2**bits), repeat=group_count)), dtype=int)
    phases = np.exp(2j * np.pi * indices / (2**bits))
    return indices, phases


def _complex_values(values, fields, prefix, channels):
    values = np.asarray(values, dtype=float)
    lookup = {field: i for i, field in enumerate(fields)}
    return np.column_stack([
        values[:, lookup[f"{prefix}_{ch}_re"]] + 1j * values[:, lookup[f"{prefix}_{ch}_im"]]
        for ch in channels
    ])


def _nmse(actual, prediction):
    power = np.sum(np.abs(actual)**2)
    _require(power > 0, "CSI reference requires nonzero future channel energy")
    return float(np.sum(np.abs(actual - prediction)**2) / power)


def _db(value):
    # Finite display value even for exact zero error/power. No floor is used
    # for the linear NMSE, energy, phase search, or Shannon rate calculation.
    return 10 * np.log10(np.maximum(value, np.finfo(float).tiny))


def _split_evidence(dataset, split, history):
    """Independently check full closed frame intervals, including the horizon.

    Checking only equal windows or group IDs is insufficient for chronological
    holdout. Every [anchor-history+1, target] interval must stay on one side.
    """
    col = {name: i for i, name in enumerate(dataset["columns"])}
    train = split["train_indices"]
    test = split["test_indices"]
    _require(len(train) > 0 and len(test) > 0 and
             len(set(train)) == len(train) and len(set(test)) == len(test) and
             not set(train).intersection(test), "CSI reference split must be nonempty and disjoint")
    rows = dataset["rows"]
    _require(all(0 <= i < len(rows) for i in train + test), "Invalid CSI split row index")

    def spans(indices):
        groups = {}
        for idx in indices:
            row = rows[idx]
            group = row[col["trajectory_id"]]
            start = int(row[col["anchor_step"]]) - history + 1
            end = int(row[col["target_step"]])
            groups.setdefault(group, []).append((start, end))
        return groups

    a, b = spans(train), spans(test)
    shared = set(a) & set(b)
    if split["strategy"] == "csi-trajectory-holdout":
        return len(shared) == 0, len(shared)
    _require(split["strategy"] == "csi-chronological-purged",
             "CSI references require trajectory holdout or purged chronological splitting")
    # Stronger than a set-intersection check: require training to predate test.
    separated = all(max(end for _, end in a[g]) < min(start for start, _ in b[g]) for g in shared)
    return separated, len(shared)


def _policy(actual, predicted, stale, provenance):
    """Return three policies' true future SNR/rate, never their predicted SNR."""
    params = provenance["parameters"]
    channels = provenance["channels"]
    group_profile = params["profile"] == "groups"
    if group_profile:
        groups = [ch for ch in channels if ch.startswith("g") and ch[1:].isdigit()]
        group_count = len(groups)
        bits = int(provenance["phase_bits"])
        code_indices, codebook = _group_codebook(group_count, bits)
        group_cols = [channels.index(ch) for ch in groups]
        direct_col = channels.index("direct") if "direct" in channels else None

        def powers(data):
            direct = data[:, direct_col, None] if direct_col is not None else 0
            return np.abs(data[:, group_cols] @ codebook.T + direct)**2

        policy_name = "quantized-group-phase-search"
        metadata = {"phase_bits": bits, "phase_count": int(len(codebook)),
                    "group_indices": provenance["groups"],
                    "phase_levels_rad": (2 * np.pi * np.arange(2**bits) / (2**bits)).tolist()}
    else:
        # Candidate effective channels use fixed unit phase and contain the
        # shared optional direct term exactly once. Choose one RIS only.
        def powers(data):
            return np.abs(data)**2

        policy_name = "single-ris-selection" if len(channels) > 1 else "fixed-phase-link"
        metadata = {"candidate_order": provenance["candidates"]}

    truth = powers(actual)
    row = np.arange(len(actual))
    p_idx = np.argmax(powers(predicted), axis=1)
    s_idx = np.argmax(powers(stale), axis=1)
    o_idx = np.argmax(truth, axis=1)
    power = np.stack([truth[row, p_idx], truth[row, s_idx], truth[row, o_idx]], axis=1)
    csi_scale = float(provenance["csi_scale"])
    link_budget = (float(provenance["tx_power_dbm"]) + float(provenance["ap_gain_db"]) +
                   float(provenance["ue_gain_db"]) - float(provenance["noise_power_dbm"]))
    snr = power * (10 ** (link_budget / 10)) / csi_scale**2
    rate = np.log2(1 + snr)
    bound = bool(np.all(power[:, :2] <= power[:, 2, None] * (1 + 1e-12)))
    decision = []
    for i in row:
        if group_profile:
            decision.append({
                "predicted_phase_indices": code_indices[p_idx[i]].tolist(),
                "persistence_phase_indices": code_indices[s_idx[i]].tolist(),
                "oracle_phase_indices": code_indices[o_idx[i]].tolist(),
            })
        else:
            decision.append({"predicted_ris_index": int(p_idx[i]),
                             "persistence_ris_index": int(s_idx[i]),
                             "oracle_ris_index": int(o_idx[i])})

    result = {"policy": policy_name, "oracle_bounded": bound,
              "mean_predicted_policy_snr_db": float(np.mean(_db(snr[:, 0]))),
              "mean_persistence_policy_snr_db": float(np.mean(_db(snr[:, 1]))),
              "mean_oracle_snr_db": float(np.mean(_db(snr[:, 2]))),
              "mean_predicted_policy_rate_bps_hz": float(np.mean(rate[:, 0])),
              "mean_persistence_policy_rate_bps_hz": float(np.mean(rate[:, 1])),
              "mean_oracle_rate_bps_hz": float(np.mean(rate[:, 2]))}
    if not group_profile and len(channels) > 1:
        result.update(selection_accuracy=float(np.mean(p_idx == o_idx)),
                      persistence_selection_accuracy=float(np.mean(s_idx == o_idx)))
    if group_profile:
        result.update(group_count=len(groups), phase_bits=bits, phase_codewords=len(codebook))
    artifact = {"type": policy_name, **metadata, "decisions": decision}
    return result, artifact, _db(snr), rate


def run_csi_forecast(data, run_project):
    """Generate causal windows, execute the reusable predictor, score held-out RF."""
    project = deepcopy(data)
    project.pop("dataset", None)  # reference always reproduces from canvas
    project.pop("predictor_model", None)
    generated = run_project({**project, "action": "dataset-generate"})
    dataset = generated.get("dataset")
    _require(isinstance(dataset, dict), "CSI reference requires the CSI Time Series Dataset Generator")
    provenance = dataset.get("provenance", {})
    _require(provenance.get("mode") == "csi-time-series",
             "CSI reference requires the CSI Time Series Dataset Generator")
    features = provenance["suggested_features"]
    targets = provenance["suggested_targets"]
    params = provenance["parameters"]
    predictors = [node for node in project["nodes"] if node.get("type") == "ml-predictor"]
    _require(len(predictors) == 1, "CSI reference needs exactly one ML Predictor")
    predictor = predictors[0].setdefault("params", {})
    predictor.update(task="regression", features=",".join(features),
                     targets=",".join(targets), groupColumn="trajectory_id")
    project["dataset"] = dataset
    learned = run_project({**project, "action": "ml-train"})
    baseline = None
    if params.get("sensorMode") == "lidar":
        # The legacy route creates the same comparator that the graph exposes
        # as a separate wired predictor. Neither path alters its holdout.
        predictor["features"] = ",".join(f for f in features if not f.startswith("lidar_"))
        baseline = run_project({**project, "action": "ml-train"})
    return score_csi_forecast(dataset, learned, baseline=baseline,
                              raw_dataset=generated.get("raw_dataset"),
                              generated_warnings=generated.get("warnings", []))


def _prediction_split(dataset, learned):
    """Bind held-out predictions to the exact received dataset, not just row count."""
    _require(learned.get("action") == "ml-train" and learned.get("result", {}).get("training_performed"),
             "CSI policy evaluation requires held-out training, not arbitrary frozen-model inference")
    split = learned.get("artifacts", {}).get("split")
    _require(isinstance(split, dict) and split.get("dataset_sha256") == sha256(_canonical(dataset)).hexdigest(),
             "CSI policy predictions must belong to the exact wired dataset")
    return split


def score_csi_forecast(dataset, learned, *, baseline=None, raw_dataset=None, generated_warnings=None):
    """Evaluate supplied held-out CSI predictions and known policy action space.

    This kernel does not generate data, select a model, or train. It is shared
    by the compatibility research route and the wired policy component.
    """
    _require(isinstance(dataset, dict), "CSI policy evaluation requires a prepared CSI dataset")
    provenance = dataset.get("provenance", {})
    _require(provenance.get("mode") == "csi-time-series" and provenance.get("native_engine") == "simris-los",
             "CSI policy evaluation requires native synthetic CSI provenance and RF budget")
    targets = provenance["suggested_targets"]
    channels = provenance["channels"]
    params = provenance["parameters"]
    history, horizon = int(params["history"]), int(params["horizon"])
    split = _prediction_split(dataset, learned)
    result = dict(learned["result"])
    prediction_targets = result.get("targets", [])
    _require(len(prediction_targets) == len(targets) and set(prediction_targets) == set(targets),
             "CSI policy requires complete future real/imaginary targets for every wired channel")
    lidar_assisted = params.get("sensorMode") == "lidar"
    full_features = result.get("features", [])
    lidar_columns = {"lidar_x_m", "lidar_y_m"}
    _require(lidar_assisted == lidar_columns.issubset(full_features),
             "CSI policy's LiDAR mode and connected predictor features must agree")
    separated, group_overlap = _split_evidence(dataset, split, history)
    _require(separated, "CSI reference holdout overlaps training frames")
    learned_rows = sorted(learned["rows"], key=lambda r: r["row_index"])
    indices = [r["row_index"] for r in learned_rows]
    _require(indices == sorted(split["test_indices"]), "CSI predictions do not cover the exact test split")
    future = np.asarray([dataset["rows"][i] for i in indices], dtype=float)
    # Do not trust model-generated actual labels; retrieve directly from the
    # generated, held-out dataset and use them independently for all policies.
    actual = _complex_values(future, dataset["columns"], "future", channels)
    stale = _complex_values(future, dataset["columns"], "lag0", channels)
    predicted = _complex_values([r["prediction"] for r in learned_rows], prediction_targets, "future", channels)
    nmse = _nmse(actual, predicted)
    persistence_nmse = _nmse(actual, stale)
    metric_parity = math.isclose(nmse, result.get("nmse", -1), rel_tol=1e-10, abs_tol=1e-12) and math.isclose(
        persistence_nmse, result.get("persistence_nmse", -1), rel_tol=1e-10, abs_tol=1e-12)
    policy, policy_artifact, snr, rate = _policy(actual, predicted, stale, provenance)
    result.update(policy, evaluated=True, profile=params["profile"],
                  generated_rows=len(dataset["rows"]), channel_count=len(channels),
                  selected_panel_count=len(provenance["candidates"]),
                  history_frames=history, horizon_frames=horizon,
                  forecast_horizon_ms=float(horizon * params["dtMs"]),
                  trajectory_overlap=group_overlap, temporal_leakage_free=bool(separated),
                  metric_parity=bool(metric_parity), nmse=nmse,
                  nmse_db=10 * math.log10(nmse) if nmse > 0 else None,
                  complex_rmse=float(np.sqrt(np.mean(np.abs(actual - predicted)**2))),
                  persistence_nmse=persistence_nmse,
                  persistence_nmse_db=10 * math.log10(persistence_nmse) if persistence_nmse > 0 else None,
                  csi_scale=float(provenance["csi_scale"]),
                  lidar_assisted=lidar_assisted,
                  direct_path_included=bool(params.get("includeDirect", False)),
                  dataset_fingerprint=provenance["fingerprint"])
    trace = []
    lookup = {col: i for i, col in enumerate(dataset["columns"])}
    for j, i in enumerate(indices):
        row = dataset["rows"][i]
        trace.append({
            "x": i, "row_index": i, "trajectory_id": row[lookup["trajectory_id"]],
            "anchor_step": row[lookup["anchor_step"]], "target_step": row[lookup["target_step"]],
            "time_s": row[lookup["target_time_s"]],
            "actual_re": float(actual[j, 0].real), "actual_im": float(actual[j, 0].imag),
            "predicted_re": float(predicted[j, 0].real), "predicted_im": float(predicted[j, 0].imag),
            "persistence_re": float(stale[j, 0].real), "persistence_im": float(stale[j, 0].imag),
            "actual_magnitude": float(abs(actual[j, 0])),
            "predicted_magnitude": float(abs(predicted[j, 0])),
            "persistence_magnitude": float(abs(stale[j, 0])),
            "predicted_policy_snr_db": float(snr[j, 0]), "persistence_policy_snr_db": float(snr[j, 1]),
            "oracle_snr_db": float(snr[j, 2]),
            "predicted_policy_rate_bps_hz": float(rate[j, 0]),
            "persistence_policy_rate_bps_hz": float(rate[j, 1]),
            "oracle_rate_bps_hz": float(rate[j, 2]),
            **policy_artifact["decisions"][j],
        })
    artifacts = {**learned["artifacts"], "dataset": dataset, "policy": policy_artifact,
                 "predictions": learned_rows}
    if raw_dataset is not None:
        artifacts["raw_dataset"] = raw_dataset
    warnings = list(dict.fromkeys((generated_warnings or []) + learned.get("warnings", []) + [
        "CSI quantities in the table are amplitude-scaled; NMSE is scale invariant. The trace displays the first channel only and pooled errors include all channels.",
        "SNR and Shannon spectral efficiency evaluate selected decisions on held-out true future CSI; they are simulated link-budget estimates, not hardware throughput.",
        "Perfect CSI is an exhaustive oracle within the same configured policy/codebook only, not a continuous per-element or coherent multi-RIS oracle.",
        "A validated reference checks data and mathematical invariants, not a guaranteed forecasting advantage over persistence."
    ]))
    if params["profile"] == "effective" and len(channels) == 1:
        warnings.append("Fixed-phase single-link forecast has no control choice: all policies have identical true future SNR/rate.")
    if result["lidar_assisted"]:
        _require(isinstance(baseline, dict),
                 "LiDAR CSI policy requires a separate CSI-only comparator")
        baseline_split = _prediction_split(dataset, baseline)
        baseline_result = baseline["result"]
        _require(baseline_result.get("features") == [f for f in full_features if not f.startswith("lidar_")] and
                 baseline_result.get("targets") == prediction_targets and
                 baseline_result.get("algorithm") == result.get("algorithm") and
                 baseline["artifacts"]["model"]["preprocessing"]["method"] ==
                 learned["artifacts"]["model"]["preprocessing"]["method"],
                 "CSI-only ablation must remove only LiDAR features and retain targets, estimator and preprocessing")
        same = (split["train_indices"] == baseline_split["train_indices"] and
                split["test_indices"] == baseline_split["test_indices"])
        _require(same, "CSI-only ablation must reuse the exact same holdout")
        result.update(csi_only_nmse=baseline["result"]["nmse"],
                      lidar_ablation_same_split=bool(same))
        artifacts["csi_only_ablation"] = {"result": baseline["result"], **baseline["artifacts"]}
        warnings.append("LiDAR ablation uses a synthetic associated target centroid, not human detection or calibrated sensor evidence; an improvement is not enforced.")
    else:
        _require(baseline is None, "CSI-only policy does not require a LiDAR ablation comparator")
    return {"action": "csi-forecast", "result": result, "trace": trace,
            "artifacts": artifacts, "warnings": warnings}

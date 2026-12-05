"""DeepSense 6G Scenario 8: bounded imported-data current-beam benchmark.

Independent WaveFlow kNN baseline, not a copy or reproduction of Jiang et al.'s
sequence neural network. No data downloader or synthetic substitute runs inside
Studio. LiDAR is the predictor; measured RF powers define supervised targets and
test oracle. Test groups are never used for preprocessing or model selection.
"""
from hashlib import sha256
import json
import math
import re

import numpy as np

from app.validators import ValidationError

SCHEMA = "waveflow-deepsense-v1"
MAX_SAMPLES = 1200
MAX_JSON_BYTES = 7_500_000
BEAMS = 64
SPLITS = ("train", "validation", "test")
SOURCE_URL = "https://www.deepsense6g.net/scenarios/Scenarios%201-9/scenario-8"
PAPER_URL = "https://doi.org/10.1109/LWC.2022.3219409"
AUTHOR_URL = "https://github.com/acyiobs/lidar_beam_tracking"
CHALLENGE_URL = "https://www.deepsense6g.net/lidar-aided-beam-prediction/"


def _fail(msg):
    raise ValidationError("DeepSense dataset: " + msg)


def _identifier(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        _fail(f"{field} must be a nonempty string (max 160 characters)")
    return value.strip()


def _array(value, shape, field, min_value=None):
    if not isinstance(value, list):
        _fail(f"{field} must be a numeric JSON array")
    try:
        probe = np.asarray(value)
        if probe.shape != shape or probe.dtype.kind not in "iuf":
            _fail(f"{field} must be numeric with shape {shape}")
        a = probe.astype(float)
    except (TypeError, ValueError, OverflowError):
        _fail(f"invalid {field}; expected shape {shape}")
    if not np.all(np.isfinite(a)) or np.any(np.abs(a) > 1e12):
        _fail(f"{field} must contain finite bounded values")
    if min_value is not None and np.any(a < min_value):
        _fail(f"{field} contains values below {min_value}")
    return a


def _read_dataset(dataset):
    """Return validated arrays; ignore file paths, supplied beam labels/features."""
    if not isinstance(dataset, dict) or dataset.get("schema") != SCHEMA:
        _fail(f"schema must be {SCHEMA!r}")
    try:
        content = json.dumps(dataset, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, OverflowError) as exc:
        _fail(f"dataset must be valid finite JSON ({type(exc).__name__})")
    if len(content) > MAX_JSON_BYTES:
        _fail(f"canonical JSON must be at most {MAX_JSON_BYTES} bytes")
    source_kind = dataset.get("source_kind")
    if source_kind not in ("deepsense6g", "analytical-fixture") or dataset.get("scenario") != 8:
        _fail("source_kind must be deepsense6g or analytical-fixture, scenario must be 8")
    unit = dataset.get("power_unit")
    if unit not in ("linear", "dB"):
        _fail("power_unit must be linear or dB, confirmed from the originating files")
    fmt = dataset.get("lidar_format")
    if fmt not in ("scr216", "angle-range"):
        _fail("lidar_format must be scr216 or angle-range")
    n_scan = 216 if fmt == "scr216" else 416
    provenance = dataset.get("provenance")
    if not isinstance(provenance, dict):
        _fail("provenance is required")
    url = provenance.get("source_url")
    if not isinstance(url, str) or not url or len(url) > 2048:
        _fail("provenance.source_url is required")
    if source_kind == "deepsense6g" and not url.startswith("https://"):
        _fail("real-data provenance requires an HTTPS source URL")
    checksum = provenance.get("source_sha256")
    if checksum is not None and (not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", checksum)):
        _fail("provenance.source_sha256 must be a hexadecimal SHA-256 digest")
    rows = dataset.get("samples")
    if not isinstance(rows, list) or not 3 <= len(rows) <= MAX_SAMPLES:
        _fail(f"samples must contain 3 to {MAX_SAMPLES} rows")
    common_angles = None
    if dataset.get("angles_rad") is not None:
        common_angles = _array(dataset["angles_rad"], (n_scan,), "angles_rad")
        if np.any(abs(common_angles) > 2 * math.pi + 1e-6):
            _fail("angles_rad must be in radians (within ±2π)")
    # SCR source tutorial uses a 216-range front scan over -90..90 degrees.
    # Explicit angles may be supplied; defaults are only for visualization; the
    # SCR predictor operates on the measured ordered range vector directly.
    if common_angles is None and fmt == "scr216":
        common_angles = np.linspace(-math.pi / 2, math.pi / 2, n_scan)
    split_of_group, ids, scan_groups = {}, set(), {}
    samples = []
    for row in rows:
        if not isinstance(row, dict):
            _fail("each sample must be an object")
        sid = _identifier(row.get("sample_id"), "sample_id")
        gid = _identifier(row.get("group_id"), "group_id")
        split = row.get("split")
        if split not in SPLITS:
            _fail(f"sample {sid}: split must be train, validation or test")
        if sid in ids:
            _fail(f"duplicate sample_id: {sid}")
        ids.add(sid)
        if split_of_group.setdefault(gid, split) != split:
            _fail(f"capture group {gid} overlaps splits")
        lidar = row.get("lidar")
        if isinstance(lidar, list) and len(lidar) == n_scan and lidar and isinstance(lidar[0], list):
            if fmt != "angle-range":
                _fail(f"sample {sid}: scr216 requires 216 scalar ranges")
            scan = _array(lidar, (n_scan, 2), f"{sid}.lidar")
            angle, distance = scan.T
        else:
            if common_angles is None:
                _fail(f"sample {sid}: angle-range scan requires angle/range pairs or common angles_rad")
            angle = common_angles
            distance = _array(lidar, (n_scan,), f"{sid}.lidar", 0)
        if np.any(abs(angle) > 2 * math.pi + 1e-6) or np.any(distance < 0) or np.any(distance > 1000):
            _fail(f"sample {sid}: angles must be radians and distances 0..1000 m")
        power = _array(row.get("power"), (BEAMS,), f"{sid}.power", 0 if unit == "linear" else None)
        if unit == "linear" and not np.max(power) > 0:
            _fail(f"sample {sid}: linear power oracle must be positive")
        # Identical nonempty observations in separate splits can be duplicated
        # samples; do not silently proceed. All-zero SCR scans can legitimately
        # recur; count them, never infer a target from their content.
        if np.any(distance > 0):
            fingerprint = sha256(np.column_stack((angle, distance)).astype("<f8").tobytes()).hexdigest()
            if scan_groups.setdefault(fingerprint, split) != split:
                _fail(f"sample {sid}: identical nonempty LiDAR observation occurs in multiple splits")
        samples.append({"id": sid, "group": gid, "split": split, "angle": angle,
                        "distance": distance, "power": power})
    partitions = {s: sorted([r for r in samples if r["split"] == s], key=lambda r: r["id"]) for s in SPLITS}
    if not all(partitions.values()):
        _fail("distinct capture groups in all train, validation and test splits are required")
    return partitions, sha256(content).hexdigest(), fmt, unit, source_kind, url


def _features(row, fmt):
    d = row["distance"]
    if fmt == "scr216":
        # Ordered 216 SCR distance samples; zero means no positive return.
        return np.r_[np.log1p(d), (d > 0).astype(float)]
    # Angle-aware pooling for the 416x2 raw scan; robust to the order of rows.
    # Flat 36 azimuth bins with closest positive return and occupied fraction.
    angle = (row["angle"] + math.pi) % (2 * math.pi)
    bins = np.minimum((angle * 36 / (2 * math.pi)).astype(int), 35)
    total = np.bincount(bins, minlength=36)
    valid = d > 0
    observed = np.bincount(bins[valid], minlength=36)
    closest = np.full(36, np.inf)
    np.minimum.at(closest, bins[valid], d[valid])
    closest[~np.isfinite(closest)] = 0
    return np.r_[np.log1p(closest), observed / np.maximum(total, 1)]


def _rank_neighbors(dist, labels, prior, k):
    """Deterministic kNN: votes, training-only prior, then lower beam index."""
    order = np.argsort(dist, axis=1, kind="stable")[:, :k]
    ranks = []
    for neighbors in order:
        votes = np.bincount(labels[neighbors], minlength=BEAMS)
        ranks.append(np.lexsort((np.arange(BEAMS), -prior, -votes))[:5])
    return np.asarray(ranks)


def _distances(train, other):
    return np.maximum(np.sum(other * other, axis=1)[:, None] + np.sum(train * train, axis=1)[None, :] - 2 * (other @ train.T), 0)


def _power_score(power, prediction, oracle, unit):
    """Linear selected/oracle and positive regret dB; zero selection is explicit."""
    best, chosen = float(power[oracle]), float(power[prediction])
    if unit == "dB":
        regret = max(0.0, best - chosen)
        return 10.0 ** (-regret / 10.0), regret
    if chosen == 0:
        return 0.0, None
    return chosen / best, 10.0 * (math.log10(best) - math.log10(chosen))


def _published():
    return {"published_top1_pct": 58.4, "published_top5_pct": 94.9,
            "reference_current_top1_pct": 58.4, "reference_current_top5_pct": 94.9}


def _sources():
    return {"dataset": SOURCE_URL, "paper": PAPER_URL, "authors_code": AUTHOR_URL,
            "challenge_format": CHALLENGE_URL,
            "reference_scope": "Authors' current-beam sequence model results, Scenario 8. Not a WaveFlow score or acceptance threshold."}


def run_deepsense(data):
    """Evaluate one local JSON data attachment; missing data remains missing."""
    dataset = data.get("dataset")
    return evaluate_deepsense(_read_dataset(dataset) if dataset is not None else None,
                              angles_supplied=bool(dataset is not None and dataset.get("angles_rad") is not None))


def evaluate_deepsense(prepared, *, angles_supplied=False):
    """Evaluate validated LiDAR/beam-power partitions supplied by the data component."""
    result = {**_published(), "dataset_ready": False, "evaluated": False,
              "real_data_verified": False, "dataset_status": "missing", "data_status": "missing"}
    warnings = ["Independent single-frame kNN baseline; not a reproduction of the published sequence neural network.",
                "Scenario 8 is vehicle-to-infrastructure at mmWave, not human detection or RIS beamforming."]
    if prepared is None:
        return {"action": "deepsense", "result": result, "rows": [], "warnings": warnings + [
            "No real dataset attached. Download original Scenario 8 data under its terms, convert locally and import the JSON. No simulated or paper score is presented as a measured result."],
                "artifacts": {"sources": _sources(), "schema": SCHEMA}}
    parts, digest, fmt, unit, kind, source = prepared
    features = {s: np.array([_features(r, fmt) for r in rs]) for s, rs in parts.items()}
    labels = {s: np.array([np.argmax(r["power"]) for r in rs]) for s, rs in parts.items()}
    mean = features["train"].mean(axis=0)
    std = features["train"].std(axis=0)
    scale = np.where(std > 1e-8, std, 1.0)
    x = {s: (f - mean) / scale for s, f in features.items()}
    prior = np.bincount(labels["train"], minlength=BEAMS)
    validation_dist = _distances(x["train"], x["validation"])
    candidates = [k for k in (1, 3, 5, 9, 15) if k <= len(x["train"])]
    scores = []
    for k in candidates:
        ranks = _rank_neighbors(validation_dist, labels["train"], prior, k)
        scores.append({"k": k, "top1_pct": 100 * float(np.mean(ranks[:, 0] == labels["validation"]))})
    selected = max(scores, key=lambda r: (r["top1_pct"], -r["k"]))
    k = selected["k"]
    ranks = _rank_neighbors(_distances(x["train"], x["test"]), labels["train"], prior, k)
    baseline = np.lexsort((np.arange(BEAMS), -prior))[:5]
    rows = []
    for sample, ranking, oracle in zip(parts["test"], ranks, labels["test"]):
        pred = int(ranking[0])
        oracle = int(oracle)
        ratio, regret = _power_score(sample["power"], pred, oracle, unit)
        base_ratio, base_regret = _power_score(sample["power"], int(baseline[0]), oracle, unit)
        probe_beam = int(ranking[np.argmax(sample["power"][ranking])])
        probe_ratio, _ = _power_score(sample["power"], probe_beam, oracle, unit)
        rows.append({"sample_id": sample["id"], "group_id": sample["group"],
                     "predicted_beam": pred, "oracle_beam": oracle,
                     "predicted_top5": ranking.tolist(), "top1_hit": pred == oracle,
                     "top5_hit": oracle in ranking, "normalized_power": ratio, "regret_db": regret,
                     "baseline_beam": int(baseline[0]), "baseline_top1_hit": int(baseline[0]) == oracle,
                     "baseline_top5_hit": oracle in baseline, "baseline_normalized_power": base_ratio,
                     "baseline_regret_db": base_regret, "top5_probe_normalized_power": probe_ratio,
                     "oracle_tie": bool(np.count_nonzero(sample["power"] == sample["power"][oracle]) > 1),
                     "selected_power": float(sample["power"][pred]), "oracle_power": float(sample["power"][oracle]),
                     "empty_scan": not bool(np.any(sample["distance"] > 0))})
    def avg(field):
        return float(np.mean([r[field] for r in rows]))
    regrets = [r["regret_db"] for r in rows if r["regret_db"] is not None]
    baseline_regrets = [r["baseline_regret_db"] for r in rows if r["baseline_regret_db"] is not None]
    ready = kind == "deepsense6g"
    status = "imported-unverified" if ready else "analytical-fixture"
    result.update({"dataset_ready": ready, "dataset_status": status, "data_status": status,
                   "evaluated": True, "dataset_sha256": digest,
                   "scenario": 8, "lidar_format": fmt, "power_unit": unit, "selected_k": k,
                   "validation_top1_pct": selected["top1_pct"],
                   "top1_pct": 100 * avg("top1_hit"), "top5_pct": 100 * avg("top5_hit"),
                   "mean_normalized_power": avg("normalized_power"),
                   "mean_regret_db": float(np.mean(regrets)) if regrets else None,
                   "zero_selected_power_count": len(rows) - len(regrets),
                   "baseline_top1_pct": 100 * avg("baseline_top1_hit"),
                   "baseline_top5_pct": 100 * avg("baseline_top5_hit"),
                   "baseline_mean_normalized_power": avg("baseline_normalized_power"),
                   "baseline_mean_regret_db": float(np.mean(baseline_regrets)) if baseline_regrets else None,
                   "baseline_zero_selected_power_count": len(rows) - len(baseline_regrets),
                   "top5_probe_mean_normalized_power": avg("top5_probe_normalized_power"),
                   "top5_probe_overhead_reduction_pct": 100 * (1 - 5 / BEAMS),
                   "oracle_tie_count": sum(r["oracle_tie"] for r in rows),
                   "empty_test_scan_count": sum(r["empty_scan"] for r in rows),
                   "group_overlap_count": 0,
                   "oracle_labels_valid": all(r["oracle_power"] == float(np.max(sample["power"])) and
                                              r["oracle_beam"] == int(np.argmax(sample["power"]))
                                              for r, sample in zip(rows, parts["test"])),
                   "top5_at_least_top1": all(not r["top1_hit"] or r["top5_hit"] for r in rows),
                   "normalized_powers_valid": all(0 <= r[field] <= 1 for r in rows for field in
                                                  ("normalized_power", "baseline_normalized_power", "top5_probe_normalized_power")),
                   **{f"{s}_count": len(rs) for s, rs in parts.items()},
                   **{f"{s}_group_count": len({r["group"] for r in rs}) for s, rs in parts.items()}})
    warnings += ["Dataset provenance is user supplied and not independently authenticated; capture-group IDs must represent actual source sequences." if ready else
                 "Analytical fixture only: these scores are NOT evidence from measured DeepSense data.",
                 "Mean regret excludes zero selected linear powers (infinite dB loss); those cases are counted separately. Power ratio includes all test samples.",
                 "Beam ID ties resolve to the lowest 0-based codebook index. Top-5 probe ratio is an extra five-measurement strategy, not a single-shot prediction.",
                 "Scores depend on selected groups and source preprocessing. No statistical generalization or causal localization is established."]
    first = parts["test"][0]
    if fmt == "scr216" and not angles_supplied:
        warnings.append("SCR216 preview uses approximate -90°..90° angles; the model uses ordered observed range values, not these display angles.")
    points = [{"x": float(d * math.cos(a)), "y": float(d * math.sin(a)), "z": 0.0,
               "label": "LiDAR return"} for a, d in zip(first["angle"], first["distance"]) if d > 0]
    return {"action": "deepsense", "result": result, "rows": rows, "point_cloud": points,
            "warnings": warnings, "artifacts": {"sources": _sources(), "schema": SCHEMA,
                 "dataset_sha256": digest, "import_source_url": source,
                 "model": {"type": "knn-current-beam", "k": k, "feature_format": fmt,
                           "normalization_mean": mean.tolist(), "normalization_scale": scale.tolist(),
                           "training_ids": [r["id"] for r in parts["train"]],
                           "training_labels": labels["train"].tolist(), "training_prior": prior.tolist(),
                           "selection": "validation top-1 then smallest k; no test tuning", "validation_scores": scores},
                 "splits": {s: sorted({r["group"] for r in rs}) for s, rs in parts.items()}}}

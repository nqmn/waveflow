"""Local, bounded JRDB point-cloud import and independent RIS research diagnostic.

No JRDB samples are bundled; access is registration-gated. The importer checks
the declared schema/provenance and disjoint sequence identifiers, not the actual
origin of user-supplied bytes. This is a small center-distance baseline, **not**
the official JRDB 3D IoU/AP benchmark. Inference never receives test boxes.
"""
from hashlib import sha256
import json
import math

import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from app.validators import ValidationError

SCHEMA = "waveflow-jrdb-v1"
SOURCE_URL = "https://jrdb.erc.monash.edu/"
LICENSE = "CC BY-NC-SA 3.0"
MAX_FRAMES = 24
MAX_POINTS_FRAME = 12000
MAX_TOTAL_POINTS = 90000
MAX_BOXES_FRAME = 260
MATCH_RADIUS = 0.6
FEATURES = ("height_span", "width_x", "width_y", "xy_radius90",
            "xy_sigma_small", "xy_sigma_large", "median_height",
            "upper_fraction", "log_point_count")
WARNINGS = [
    "JRDB is a registration-gated dataset (CC BY-NC-SA 3.0). No raw JRDB data is bundled. The user's source declaration and conversion are not independently authenticated.",
    "A lightweight voxel-cluster classifier and center-distance detector, not the JRDB official 3D IoU/AP benchmark. Scene/sequence IDs, point alignment and annotation coverage depend on user input; performance on a compact subset is not generalizable.",
    "The 3D bounding-box center is an evaluation-only proxy for a receiver; the command uses cluster center and supplied LiDAR-to-world yaw/translation. It is not a measured RF receiver or position calibration.",
    "Fixed-normal vertical, half-wavelength UPA with ideal equal-amplitude far-field paths. The outputs are simulated normalized array factors only, not measured RF, SNR or calibrated throughput. Excludes blockage, multipath, mutual coupling and near-field focusing.",
]


def _fail(message):
    raise ValidationError("JRDB import: " + message)


def _number(value, name, lo, hi):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _fail(f"{name} must be numeric")
    if not lo <= value <= hi or not math.isfinite(value):
        _fail(f"{name} must be between {lo} and {hi}")
    return float(value)


def _vector(value, name, lo=-1000, hi=1000):
    if not isinstance(value, list) or len(value) != 3:
        _fail(f"{name} must be an XYZ triplet")
    return np.array([_number(v, name, lo, hi) for v in value], dtype=float)


def _identifier(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 150:
        _fail(f"{name} must be a nonempty string up to 150 characters")
    return value


def _parse_dataset(dataset):
    if not isinstance(dataset, dict) or dataset.get("schema") != SCHEMA:
        _fail(f"schema must be {SCHEMA}")
    source_kind = dataset.get("source_kind", "jrdb")
    if source_kind not in ("jrdb", "analytical-fixture"):
        _fail("source_kind must be jrdb or analytical-fixture")
    if dataset.get("source") != "JRDB" or dataset.get("license") != LICENSE:
        _fail(f"declare source JRDB and license {LICENSE}; do not pass synthetic data as JRDB")
    # Accept official source only; no remote fetching is undertaken.
    source_url = dataset.get("source_url")
    if not isinstance(source_url, str) or source_url.rstrip("/") not in (
        SOURCE_URL.rstrip("/"), "https://jrdb.erc.monash.edu/dataset",
        "https://jrdb.erc.monash.edu/downloads",
    ):
        _fail("source_url must point to the official JRDB website")
    split = dataset.get("sequence_split")
    if not isinstance(split, dict):
        _fail("sequence_split must contain train and test lists")
    partitions = {}
    for role in ("train", "test"):
        sequences = split.get(role)
        if not isinstance(sequences, list) or not 1 <= len(sequences) <= MAX_FRAMES:
            _fail(f"sequence_split.{role} must be nonempty")
        parsed = [_identifier(v, "sequence") for v in sequences]
        if len(set(parsed)) != len(parsed):
            _fail("duplicate sequence in split")
        partitions[role] = set(parsed)
    overlap = partitions["train"] & partitions["test"]
    if overlap:
        _fail("train/test sequence leakage: " + ", ".join(sorted(overlap)))
    frames = dataset.get("frames")
    if not isinstance(frames, list) or not 2 <= len(frames) <= MAX_FRAMES:
        _fail(f"frames must contain 2–{MAX_FRAMES} entries")
    parsed, keys, actual_sequences, cloud_hashes = [], set(), set(), {}
    count = 0
    for raw in frames:
        if not isinstance(raw, dict):
            _fail("each frame must be an object")
        sequence = _identifier(raw.get("sequence"), "sequence")
        frame_id = _identifier(raw.get("frame_id"), "frame_id")
        key = (sequence, frame_id)
        if key in keys:
            _fail("duplicate sequence/frame_id")
        keys.add(key)
        actual_sequences.add(sequence)
        role = "train" if sequence in partitions["train"] else "test" if sequence in partitions["test"] else None
        if role is None:
            _fail("every frame sequence must be declared in the split")
        p = raw.get("points")
        if not isinstance(p, list) or not 12 <= len(p) <= MAX_POINTS_FRAME:
            _fail(f"each frame must contain 12–{MAX_POINTS_FRAME} XYZ points")
        count += len(p)
        if count > MAX_TOTAL_POINTS:
            _fail(f"total points exceed {MAX_TOTAL_POINTS}")
        points = np.stack([_vector(row, "point XYZ", -200, 200) for row in p])
        # Prevent exact duplicate observations crossing sequence IDs (even after
        # reordering). This cannot detect near-duplicate/misnamed scenes.
        sorted_points = points[np.lexsort((points[:, 2], points[:, 1], points[:, 0]))]
        digest = sha256(sorted_points.astype("<f8").tobytes()).hexdigest()
        if digest in cloud_hashes and cloud_hashes[digest] != role:
            _fail("identical point cloud appears in both splits")
        cloud_hashes[digest] = role
        boxes = raw.get("boxes")
        if not isinstance(boxes, list) or len(boxes) > MAX_BOXES_FRAME:
            _fail(f"boxes must be a list of at most {MAX_BOXES_FRAME} pedestrian cuboids")
        cuboids = []
        for b in boxes:
            if not isinstance(b, dict):
                _fail("box must be an object")
            cuboids.append({
                "center": _vector(b.get("center"), "box.center", -200, 200),
                "size": _vector(b.get("size"), "box.size", 0.01, 10),
                "yaw_deg": _number(b.get("yaw_deg"), "box.yaw_deg", -360, 360),
            })
        pose = raw.get("sensor_to_world")
        if not isinstance(pose, dict):
            _fail("sensor_to_world requires translation_m and yaw_deg")
        parsed.append({
            "sequence": sequence, "frame_id": frame_id, "role": role,
            "points": points, "boxes": cuboids, "digest": digest,
            "translation": _vector(pose.get("translation_m"), "translation_m"),
            "yaw_deg": _number(pose.get("yaw_deg"), "sensor yaw_deg", -360, 360),
            "ground_z": _number(raw.get("ground_z_m"), "ground_z_m", -20, 20),
        })
    if actual_sequences != partitions["train"] | partitions["test"]:
        _fail("all declared sequences must contain imported frames")
    return parsed, partitions


def _rotation(yaw_deg):
    a = np.radians(yaw_deg)
    return np.array([[np.cos(a), -np.sin(a), 0],
                     [np.sin(a), np.cos(a), 0], [0, 0, 1]])


def _to_world(points, frame):
    return np.asarray(points) @ _rotation(frame["yaw_deg"]).T + frame["translation"]


def _extract_candidates(points, ground_z):
    """Point-only candidates, no annotation-dependent cropping or clustering.

    Restrict to observed points within 25m, above known floor; voxelize XY before
    connecting neighboring cells. Complexity is bounded by occupied cells.
    """
    ids = np.flatnonzero(
        (points[:, 2] > ground_z + .08) &
        (points[:, 2] < ground_z + 2.8) &
        (np.linalg.norm(points[:, :2], axis=1) <= 25)
    )
    if len(ids) < 6:
        return []
    pts = points[ids]
    cells, group = np.unique(np.floor(pts[:, :2] / .25).astype(int), axis=0, return_inverse=True)
    pairs = cKDTree(cells).query_pairs(math.sqrt(2) + 1e-9, output_type="ndarray")
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])),
                       shape=(len(cells), len(cells))).tocsr()
    _, labels = connected_components(graph, directed=False)
    point_groups = labels[group]
    candidates = []
    # Sort once instead of repeated O(points × components) scans.
    order = np.argsort(point_groups, kind="stable")
    boundaries = np.flatnonzero(np.diff(point_groups[order])) + 1
    for member in np.split(order, boundaries):
        if len(member) < 6:
            continue
        p = pts[member]
        p05, p95 = np.quantile(p, [0.05, 0.95], axis=0)
        extent = p95 - p05
        # Fixed geometric proposal gate (independent of label and split).
        # Very broad clusters are unlikely to represent a single pedestrian.
        if max(extent[:2]) > 3.5 or extent[2] < .15:
            continue
        center = np.median(p, axis=0)
        # Vertical mid-extents yield a more stable receiver-center proxy than
        # sparse or height-biased median returns.
        center[2] = (p05[2] + p95[2]) / 2
        radial = np.linalg.norm(p[:, :2] - center[:2], axis=1)
        ev = np.sqrt(np.maximum(np.linalg.eigvalsh(np.cov(p[:, :2].T)), 0))
        feature = np.array([extent[2], extent[0], extent[1], np.quantile(radial, .9),
                            ev[0], ev[1], center[2] - ground_z,
                            np.mean(p[:, 2] > ground_z + 1.15), math.log1p(len(p))])
        candidates.append({"center": center, "features": feature, "indices": ids[member]})
        if len(candidates) > 256:
            _fail("too many candidate clusters; downsample or crop by a fixed scene-level rule")
    return candidates


def _in_box(points, box):
    # Sensor-frame oriented cuboid, center and size [length,width,height].
    local = (points - box["center"]) @ _rotation(box["yaw_deg"])
    return np.all(np.abs(local) <= box["size"] / 2 + .04, axis=1)


def _training_label(candidate, frame):
    p = frame["points"][candidate["indices"]]
    fractions = [np.mean(_in_box(p, box)) for box in frame["boxes"]]
    return int(max(fractions, default=0) >= .5)


def _fit(features, labels):
    if np.count_nonzero(labels == 0) < 2 or np.count_nonzero(labels == 1) < 2:
        _fail("training split needs at least two positive and two negative candidate clusters; import more diverse scenes")
    mu, sigma = features.mean(axis=0), np.maximum(features.std(axis=0), 1e-8)
    design = np.column_stack([np.ones(len(features)), (features - mu) / sigma])
    w = np.where(labels, len(labels) / (2 * np.sum(labels)),
                 len(labels) / (2 * (len(labels) - np.sum(labels))))
    coef = np.linalg.solve(design.T @ (design * w[:, None]) + np.diag([.01] + [1.] * len(FEATURES)),
                           design.T @ (labels * w))
    return mu, sigma, coef


def _predict(candidates, model):
    mu, sigma, coef = model
    detected = []
    for c in candidates:
        score = float(np.r_[1., (c["features"] - mu) / sigma] @ coef)
        if score >= .5:
            detected.append({**c, "score": score})
    return sorted(detected, key=lambda c: -c["score"])


def _match(detected, boxes):
    """Greedy nearest center-distance matching; no box signal to inference."""
    pairs = [(float(np.linalg.norm(c["center"][:2] - b["center"][:2])), i, j)
             for i, c in enumerate(detected) for j, b in enumerate(boxes)
             if np.linalg.norm(c["center"][:2] - b["center"][:2]) <= MATCH_RADIUS]
    matches, used_truth = {}, set()
    for distance, i, j in sorted(pairs):
        if i not in matches and j not in used_truth:
            matches[i] = (j, distance)
            used_truth.add(j)
    return matches


def _setup_rf(data):
    from app.studio import _project, _select, _freq, _number as param
    nodes, _, settings, selection = _project(data)
    byname = {n["name"]: n for n in nodes}
    ap, ris = [byname[_select(nodes, selection, k)] for k in ("ap", "ris")]
    position = lambda n: np.array([n["x"], n["y"], n["z"]], dtype=float)
    origin = position(ris)
    delta = position(ap) - origin
    if np.linalg.norm(delta) < 1e-6:
        raise ValidationError("Distinct AP and RIS locations required")
    freq = _freq(ris["params"], _freq(ap["params"]))
    if not math.isclose(freq, _freq(ap["params"], freq)):
        raise ValidationError("AP/RIS frequency mismatch")
    n = param(ris["params"], ["arraySize", "N"], 8, 2, 32, integer=True)
    bits = param(ris["params"], "bits", 2, 1, 4, integer=True)
    normal_angle = param(ris["params"], "normalAngle", 90, -360, 360)
    max_angle = param(ris["params"], "maxAngle", 90, 1, 90)
    angle = np.radians(normal_angle)
    normal = np.array([np.cos(angle), np.sin(angle), 0])
    tangent = np.array([-np.sin(angle), np.cos(angle), 0])
    wavelength = 299792458.0 / (freq * 1e9)
    axis = (np.arange(n) - (n - 1) / 2) * wavelength / 2
    h, v = np.meshgrid(axis, axis)
    relative = h.ravel()[:, None] * tangent + v.ravel()[:, None] * np.array([0, 0, 1])
    return dict(origin=origin, u_in=delta / np.linalg.norm(delta), normal=normal,
                elements=relative, k=2*np.pi/wavelength, n=n, bits=bits,
                max_angle=max_angle, name=ris["name"], frequency_ghz=freq,
                ris_normal_deg=normal_angle, ap_distance=float(np.linalg.norm(delta)),
                fraunhofer_m=2 * (math.sqrt(2) * (n-1) * wavelength/2)**2 / wavelength)


def _azimuth(origin, target):
    d = target - origin
    return math.degrees(math.atan2(d[1], d[0])) if np.linalg.norm(d[:2]) > 1e-8 else None


def _direction(rf, target):
    d = target - rf["origin"]
    length = np.linalg.norm(d)
    return d / length if length > 1e-8 else None


def _incidence_allowed(rf, direction):
    if direction is None:
        return False
    # Strictly front-facing (grazing wave excluded); maximum cone half-angle.
    cosine = float(direction @ rf["normal"])
    return cosine > 1e-8 and cosine >= math.cos(math.radians(rf["max_angle"])) - 1e-9


def _array_db(rf, phase, direction):
    if direction is None:
        return None
    spatial = rf["k"] * (rf["elements"] @ (rf["u_in"] + direction))
    amplitude = abs(np.mean(np.exp(1j * (phase + spatial))))
    return float(np.clip(20 * np.log10(max(amplitude, 1e-6)), -120, 0))


def _phase_command(rf, estimated, truth=None):
    from core.physics import Physics
    u_out = _direction(rf, estimated)
    requested = _azimuth(rf["origin"], estimated)
    distance = float(np.linalg.norm(estimated - rf["origin"]))
    if not _incidence_allowed(rf, rf["u_in"]) or not _incidence_allowed(rf, u_out):
        return {"requested_angle_deg": requested, "steering_allowed": False}, None
    with np.errstate(invalid="raise"):
        ideal = np.mod(-rf["k"] * (rf["elements"] @ (rf["u_in"] + u_out)), 2*np.pi)
        quantized = Physics.quantize_phase_to_bits(ideal, rf["bits"])
        step = 360 / 2 ** rf["bits"]
        ideal_deg, quantized_deg = np.degrees(ideal), np.mod(np.degrees(quantized), 360)
        error = np.abs((quantized_deg - ideal_deg + 180) % 360 - 180)
        off_grid = int(np.count_nonzero(~np.isclose(quantized_deg / step, np.round(quantized_deg / step), atol=1e-8)))
        truth_direction = _direction(rf, truth) if truth is not None else None
        truth_allowed = truth_direction is not None and _incidence_allowed(rf, truth_direction)
        ideal_db = _array_db(rf, ideal, u_out)
        result = {"requested_angle_deg": requested, "steering_allowed": True,
                  "estimated_distance_m": distance,
                  "far_field_distance_ok": bool(min(distance, rf["ap_distance"]) >= rf["fraunhofer_m"]),
                  "ideal_at_estimate_dB": ideal_db,
                  "quantized_at_estimate_dB": _array_db(rf, quantized, u_out),
                  "quantized_at_truth_dB": _array_db(rf, quantized, truth_direction) if truth_allowed else None,
                  "truth_within_fov": bool(truth_allowed), "invalid_phase_count": off_grid,
                  "max_phase_error_deg": float(np.max(error)),
                  "phase_error_bounded": bool(np.max(error) <= step / 2 + 1e-7)}
        n = rf["n"]
        grid = {"ideal_deg": ideal_deg.reshape(n, n).tolist(),
                "quantized_deg": quantized_deg.reshape(n, n).tolist(),
                "error_deg": error.reshape(n, n).tolist()}
        return result, {"ris_name": rf["name"], "grid_size": n,
                        "bits": rf["bits"], "phase_grid": grid}


def _missing():
    return {"action": "jrdb-human", "result": {
        "dataset_required": True, "dataset_ready": False, "data_status": "missing",
        "evaluated": False, "source": SOURCE_URL, "license": LICENSE,
    }, "warnings": [
        "JRDB data must be obtained from the official site after login and licence acceptance. Import a converted local JSON file; no synthetic placeholder is treated as real data.",
        "No frames were imported, no detector was trained, and no detection or RF results exist.",
    ] + WARNINGS}


def run_jrdb_human(data):
    """Run sequence-disjoint local detector and ideal RIS command evaluation."""
    dataset = data.get("dataset")
    if dataset is None:
        return _missing()
    frames, partitions = _parse_dataset(dataset)
    return evaluate_jrdb_human(data, frames, partitions, _dataset_metadata(dataset))


def _dataset_metadata(dataset):
    return {"source_kind": dataset.get("source_kind", "jrdb"),
            "source_url": dataset["source_url"],
            "input_sha256": sha256(json.dumps(dataset, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}


def evaluate_jrdb_human(data, frames, partitions, metadata):
    """Evaluate connected validated observations and wired fixed-panel geometry."""
    if frames is None:
        return _missing()
    rf = _setup_rf(data)
    training, labels, train_evidence = [], [], []
    for frame in frames:
        if frame["role"] != "train":
            continue
        for candidate in _extract_candidates(frame["points"], frame["ground_z"]):
            label = _training_label(candidate, frame)
            training.append(candidate["features"])
            labels.append(label)
            train_evidence.append({"sequence": frame["sequence"], "frame_id": frame["frame_id"],
                                   "features": candidate["features"].tolist(), "train_label": label})
    if not training:
        _fail("no usable training candidates")
    model = _fit(np.asarray(training), np.asarray(labels))
    rows, phase, cloud, trace = [], None, [], []
    tp = fp = fn = 0
    errors, angles, response_errors, phase_errors = [], [], [], []
    invalid_phase_count = command_count = angular_matches = 0
    fov_misses = 0
    for idx, frame in enumerate(f for f in frames if f["role"] == "test"):
        detected = _predict(_extract_candidates(frame["points"], frame["ground_z"]), model)
        # Inference complete. Evaluation only receives holdout labels after this line.
        matches = _match(detected, frame["boxes"])
        tp += len(matches)
        fp += len(detected) - len(matches)
        fn += len(frame["boxes"]) - len(matches)
        errors.extend(distance for _, distance in matches.values())
        # Highest classifier score selects one receiver, independent of held-out GT.
        chosen = detected[0] if detected else None
        row = {"frame": idx, "sequence": frame["sequence"], "frame_id": frame["frame_id"],
               "detected_count": len(detected), "ground_truth_count": len(frame["boxes"]),
               "matched_count": len(matches), "false_positives": len(detected)-len(matches),
               "false_negatives": len(frame["boxes"])-len(matches), "point_count": len(frame["points"])}
        if chosen:
            estimate = _to_world(chosen["center"], frame)
            row.update(estimated_x_m=float(estimate[0]), estimated_y_m=float(estimate[1]),
                       estimated_z_m=float(estimate[2]), classifier_score=chosen["score"])
            truth = None
            if 0 in matches:
                j, dist = matches[0]
                truth = _to_world(frame["boxes"][j]["center"], frame)
                truth_angle = _azimuth(rf["origin"], truth)
                estimated_angle = _azimuth(rf["origin"], estimate)
                row.update(true_x_m=float(truth[0]), true_y_m=float(truth[1]),
                           true_z_m=float(truth[2]), localization_error_m=dist)
                if estimated_angle is not None and truth_angle is not None:
                    angular_error = abs((estimated_angle - truth_angle + 180) % 360 - 180)
                    row.update(target_angle_deg=truth_angle, angle_error_deg=angular_error)
                    angles.append(angular_error)
                    angular_matches += 1
            rf_result, grid = _phase_command(rf, estimate, truth)
            row.update(rf_result)
            if grid:
                phase = grid
                command_count += 1
                invalid_phase_count += rf_result["invalid_phase_count"]
                phase_errors.append(rf_result["max_phase_error_deg"])
                response_errors.append(abs(rf_result["ideal_at_estimate_dB"]))
            else:
                fov_misses += 1
        rows.append(row)
        trace.append({"x": idx, "y": row.get("angle_error_deg"),
                      "quantized_at_estimate_dB": row.get("quantized_at_estimate_dB"),
                      "quantized_at_truth_dB": row.get("quantized_at_truth_dB"),
                      "estimated_x_m": row.get("estimated_x_m"), "estimated_y_m": row.get("estimated_y_m"),
                      "true_x_m": row.get("true_x_m"), "true_y_m": row.get("true_y_m")})
        # First held-out frame, raw measured LiDAR points in declared world frame.
        if idx == 0:
            selected = {int(i) for c in detected for i in c["indices"]}
            cloud = [{"x": float(p[0]), "y": float(p[1]), "z": float(p[2]),
                      "label": "detected" if i in selected else "background"}
                     for i, p in enumerate(_to_world(frame["points"], frame))]
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None
    result = {
        "dataset_required": True, "dataset_ready": metadata["source_kind"] == "jrdb",
        "data_status": "ready" if metadata["source_kind"] == "jrdb" else "analytical-fixture",
        "evaluated": True, "source_provenance_verified": False,
        "train_sequence_count": len(partitions["train"]), "test_sequence_count": len(partitions["test"]),
        "sequence_overlap_count": 0, "train_frame_count": sum(f["role"] == "train" for f in frames),
        "test_frame_count": len(rows), "train_candidate_count": len(training),
        "train_positive_count": sum(labels), "train_negative_count": len(labels)-sum(labels),
        "true_positives": tp, "false_positives": fp, "false_negatives": fn,
        "precision": precision, "recall": recall, "f1_score": f1,
        "localization_match_radius_m": MATCH_RADIUS,
        "localization_rmse_m": float(np.sqrt(np.mean(np.square(errors)))) if errors else None,
        "selected_target_angular_matches": angular_matches,
        "mean_angle_error_deg": float(np.mean(angles)) if angles else None,
        "phase_commands": command_count, "fov_blocked_commands": fov_misses,
        "phase_bits": rf["bits"], "ris_normal_deg": rf["ris_normal_deg"],
        "fraunhofer_distance_m": rf["fraunhofer_m"], "ap_distance_m": rf["ap_distance"],
        "far_field_distance_warnings": sum(r.get("far_field_distance_ok") is False for r in rows),
        "ap_front_side": bool(_incidence_allowed(rf, rf["u_in"])),
        "invalid_phase_count": invalid_phase_count if command_count else None,
        "max_phase_error_deg": max(phase_errors, default=None),
        "phase_error_bounded": max(phase_errors) <= 180/2**rf["bits"] + 1e-7 if command_count else None,
        "max_ideal_focus_error_dB": max(response_errors, default=None),
    }
    mu, sigma, coef = model
    output = {
        "action": "jrdb-human", "result": result, "rows": rows, "trace": trace,
        "point_cloud": cloud, "warnings": WARNINGS[:],
        "artifacts": {"schema": SCHEMA, "source_kind": metadata["source_kind"], "source_url": metadata["source_url"],
                      "declared_license": LICENSE,
                      "input_sha256": metadata["input_sha256"],
                      "sequence_split": {k: sorted(v) for k, v in partitions.items()},
                      "frame_observation_hashes": [{"sequence": f["sequence"], "frame_id": f["frame_id"],
                                                   "sha256_sorted_xyz_f64": f["digest"]} for f in frames],
                      "detector_model": {"algorithm": "weighted standardized ridge classifier",
                                         "features": list(FEATURES), "mean": mu.tolist(), "scale": sigma.tolist(),
                                         "coefficients": coef.tolist(), "threshold": .5,
                                         "training_candidates": train_evidence}},
    }
    if metadata["source_kind"] == "analytical-fixture":
        output["warnings"].append("Analytical fixture only (invented coordinates): exercises detector/steering code, not real JRDB evidence. Dataset readiness is false.")
    if phase:
        output["phases"] = phase
    if result["far_field_distance_warnings"]:
        output["warnings"].append("Some commanded targets/APs are closer than the ideal array Fraunhofer distance; interpret those array factors as diagnostics only.")
    if not command_count:
        output["warnings"].append("No in-FOV beam command was produced; phase checks are unavailable.")
    return output

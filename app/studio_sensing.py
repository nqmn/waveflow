"""Reproducible synthetic LiDAR/ML reference experiments for Studio.

This is deliberately a bounded research *reference* model, not a scanner/ray-
tracing model. Inference receives noisy point coordinates, never simulator
labels or the true target position. Truth is retained only for training labels
and held-out scoring. Existing WaveFlow connect() evaluates RF link estimates;
this module does not duplicate the channel physics.
"""
from copy import deepcopy
from hashlib import sha256
import math

import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from app.validators import ValidationError

_FEATURES = (
    "z05", "z50", "z95", "z_span", "radius50", "radius90",
    "xy_std_small", "xy_std_large", "lower_width", "upper_width",
    "lower_fraction", "upper_fraction", "point_count_log",
    "width_profile_cv", "head_to_torso_radius", "leg_to_torso_radius",
)
_DATASET_VERSION = "idealized-lidar-clusters-v1"
_TRAIN_SCENES = 96
_CALIBRATION_SCENES = 36
_TEST_SCENES = 36
_MATCH_RADIUS_M = 0.5


def _rng(seed, role, index=0):
    """Independent streams by split and case, even when a benchmark is repeated."""
    return np.random.default_rng(np.random.SeedSequence([seed, role, index]))


def _position(node):
    return np.array([node["x"], node["y"], node["z"]], dtype=float)


def _azimuth(origin, target):
    delta = np.asarray(target)[:2] - np.asarray(origin)[:2]
    if math.hypot(delta[0], delta[1]) < 1e-6:
        raise ValidationError("Target and RIS must have distinct horizontal locations")
    return math.degrees(math.atan2(delta[1], delta[0]))


def _angle_error(angle, truth):
    return abs((angle - truth + 180.0) % 360.0 - 180.0)


def _human_points(center, height, rng, n=144):
    """Simplified human geometry: legs, torso, head ellipsoid surfaces.

    Sampling is intentionally idealized (all visible directions), so these are
    not claims about realistic observed return density or occlusions.
    """
    theta = rng.uniform(0.0, 2.0 * math.pi, n)
    z = rng.uniform(0.05, 0.98, n)
    width = np.select(
        [z < 0.43, z < 0.78, z < 0.86], [0.095, 0.24, 0.17],
        default=0.105,
    )
    leg = np.where(z < 0.43, rng.choice([-0.12, 0.12], n), 0.0)
    scale = rng.uniform(0.8, 1.2, n)
    xyz = np.column_stack((
        leg + width * scale * np.cos(theta),
        0.72 * width * scale * np.sin(theta),
        z * height,
    ))
    rotation = rng.uniform(0.0, 2.0 * math.pi)
    matrix = np.array([[math.cos(rotation), -math.sin(rotation)],
                       [math.sin(rotation), math.cos(rotation)]])
    xyz[:, :2] = xyz[:, :2] @ matrix.T
    return xyz + center


def _clutter_points(center, rng):
    """Non-human boxes/columns, including human-sized confounders."""
    height = rng.uniform(0.28, 2.15)
    rx = rng.uniform(0.12, 0.65)
    ry = rng.uniform(0.10, 0.62)
    n = int(rng.integers(60, 170))
    z = rng.uniform(0.03, height, n)
    theta = rng.uniform(0, 2 * math.pi, n)
    if rng.random() < 0.5:
        # Vertically extruded rectangle, sampled around its perimeter.
        u = np.cos(theta)
        v = np.sin(theta)
        scale = np.maximum(abs(u), abs(v))
        x, y = rx * u / scale, ry * v / scale
    else:
        x, y = rx * np.cos(theta), ry * np.sin(theta)
    return np.column_stack((x, y, z)) + center


def _scene(sensor, human, ground_z, height, max_range, noise, rng):
    """Produce shuffled XYZ measurements and evaluation-only label array."""
    points, truth = [], []
    if human is not None:
        p = _human_points(human, height, rng)
        points.append(p)
        truth.append(np.ones(len(p), dtype=bool))
    radius = max(0.5, min(max_range * 0.70, 10.0))
    centers = [] if human is None else [np.asarray(human)[:2]]
    for _ in range(4):
        for _attempt in range(30):
            xy = sensor[:2] + rng.uniform(-radius, radius, 2)
            if all(np.linalg.norm(xy - c) > 1.35 for c in centers):
                break
        else:
            continue
        centers.append(xy)
        p = _clutter_points(np.r_[xy, ground_z], rng)
        points.append(p)
        truth.append(np.zeros(len(p), dtype=bool))
    # Floor and sparse airborne returns test ground removal/cluster filtering.
    floor = np.column_stack((
        sensor[0] + rng.uniform(-radius, radius, 100),
        sensor[1] + rng.uniform(-radius, radius, 100),
        np.full(100, ground_z),
    ))
    sparse = np.column_stack((
        sensor[0] + rng.uniform(-radius, radius, 24),
        sensor[1] + rng.uniform(-radius, radius, 24),
        ground_z + rng.uniform(0.2, 2.3, 24),
    ))
    points.extend([floor, sparse])
    truth.extend([np.zeros(len(floor), dtype=bool), np.zeros(len(sparse), dtype=bool)])
    xyz, labels = np.concatenate(points), np.concatenate(truth)
    xyz += rng.normal(0.0, noise, xyz.shape)
    mask = np.linalg.norm(xyz - sensor, axis=1) <= max_range
    xyz, labels = xyz[mask], labels[mask]
    perm = rng.permutation(len(xyz))
    return xyz[perm], labels[perm]


def _features(xyz, ground_z):
    z = xyz[:, 2] - ground_z
    xy = xyz[:, :2]
    center = np.median(xy, axis=0)
    dist = np.linalg.norm(xy - center, axis=1)
    z05, z50, z95 = np.quantile(z, [0.05, 0.50, 0.95])
    lower = z <= z05 + (z95 - z05) / 3.0
    upper = z >= z95 - (z95 - z05) / 3.0
    eigen = np.sqrt(np.maximum(np.linalg.eigvalsh(np.cov(xy.T)), 0.0))
    # Human cross-section varies by height. Constant section clutter is a
    # realistic confounder: summarize the radius profile without using labels.
    fraction = np.clip((z - z05) / max(z95 - z05, 1e-6), 0.0, 1.0)
    vertical_bands = [dist[(fraction >= a) & (fraction < b)]
                      for a, b in zip(np.linspace(0, 1, 7)[:-1], np.linspace(0, 1, 7)[1:])]
    profile = np.array([np.median(band) if len(band) else np.median(dist)
                        for band in vertical_bands])
    torso = max(np.mean(profile[2:5]), 0.02)
    features = np.array([
        z05, z50, z95, z95 - z05, *np.quantile(dist, [.5, .9]), *eigen,
        np.median(dist[lower]) if np.any(lower) else 0.0,
        np.median(dist[upper]) if np.any(upper) else 0.0,
        np.mean(lower), np.mean(upper), math.log1p(len(xyz)),
        np.std(profile) / max(np.mean(profile), .02), profile[-1] / torso,
        np.mean(profile[:2]) / torso,
    ])
    return features, center


def _clusters(points, ground_z):
    """No simulator labels supplied. Cluster XY above known ground plane."""
    ids = np.flatnonzero(points[:, 2] > ground_z + 0.13)
    if len(ids) < 12:
        return []
    xyz = points[ids]
    pairs = cKDTree(xyz[:, :2]).query_pairs(0.24, output_type="ndarray")
    graph = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])),
                       shape=(len(ids), len(ids))).tocsr()
    _, groups = connected_components(graph, directed=False)
    candidates = []
    for g in np.unique(groups):
        member = ids[groups == g]
        if len(member) < 12:
            continue
        feature, center = _features(points[member], ground_z)
        candidates.append({"indices": member, "features": feature, "center": center})
    return candidates


def _fit_classifier(x, y):
    """Regularized, standardized least-squares binary classifier (actual fit)."""
    mean = x.mean(axis=0)
    scale = np.maximum(x.std(axis=0), 1e-8)
    z = (x - mean) / scale
    z = np.column_stack([np.ones(len(z)), z])
    weights = np.ones(len(y))
    for label in (0, 1):
        weights[y == label] = len(y) / (2.0 * max(1, np.sum(y == label)))
    w = np.linalg.solve(z.T @ (weights[:, None] * z)
                        + np.diag([0.01] + [1.0] * x.shape[1]),
                        z.T @ (weights * y))
    return {"mean": mean, "scale": scale, "weights": w, "threshold": 0.5}


def _score(classifier, features):
    z = (features - classifier["mean"]) / classifier["scale"]
    return float(classifier["weights"][0] + z @ classifier["weights"][1:])


def _detect(points, model, ground_z):
    scored = [{**c, "score": _score(model, c["features"])}
              for c in _clusters(points, ground_z)]
    scored.sort(key=lambda c: c["score"], reverse=True)
    return scored[0] if scored and scored[0]["score"] >= model["threshold"] else None


def _benchmark_case(sensor, ground_z, max_range, noise, seed, role, idx):
    rng = _rng(seed, role, idx)
    # Alternating positive/negative scenes, disjoint RNG streams for train/test.
    radius = max(0.2, min(max_range * 0.50, 7.0))
    theta = rng.uniform(-math.pi, math.pi)
    distance = rng.uniform(0.2 * radius, radius)
    human = np.array([
        sensor[0] + distance * math.cos(theta),
        sensor[1] + distance * math.sin(theta), ground_z,
    ]) if idx % 2 == 0 else None
    height = rng.uniform(1.38, 1.92)
    points, labels = _scene(sensor, human, ground_z, height, max_range, noise, rng)
    return points, labels, human


def _train_detector(sensor, ground_z, max_range, noise, seed):
    records = []
    for idx in range(_TRAIN_SCENES):
        points, labels, _ = _benchmark_case(sensor, ground_z, max_range, noise, seed, 101, idx)
        for c in _clusters(points, ground_z):
            # Training-only label, by majority simulated point provenance.
            label = int(np.mean(labels[c["indices"]]) > 0.50)
            records.append((idx, c["features"], label))
    if not records:
        raise ValidationError("LiDAR range/noise produce no training clusters")
    features = np.array([r[1] for r in records])
    labels = np.array([r[2] for r in records], dtype=int)
    if len(np.unique(labels)) != 2:
        raise ValidationError("LiDAR benchmark did not produce two training classes")
    model = _fit_classifier(features, labels)
    # Select the score threshold exclusively on a 3rd, disjoint validation
    # split; the final test is not consulted. Maximize matched-detection F1.
    calibration = []
    for idx in range(_CALIBRATION_SCENES):
        points, _, human = _benchmark_case(sensor, ground_z, max_range, noise, seed, 151, idx)
        candidates = _clusters(points, ground_z)
        top = max(candidates, key=lambda c: _score(model, c["features"])) if candidates else None
        score = _score(model, top["features"]) if top is not None else None
        error = float(np.linalg.norm(top["center"] - human[:2])) if top is not None and human is not None else None
        calibration.append({"scene_id": f"cal-{idx:03d}", "human_present": human is not None,
                            "score": score, "match_error_m": error})
    thresholds = sorted({0.5, *(r["score"] for r in calibration if r["score"] is not None)})
    def objective(threshold):
        tp = fp = fn = 0
        for row in calibration:
            detected = row["score"] is not None and row["score"] >= threshold
            matched = detected and row["match_error_m"] is not None and row["match_error_m"] <= _MATCH_RADIUS_M
            tp += int(matched)
            fp += int(detected and not matched)
            fn += int(row["human_present"] and not matched)
        f1 = 2.0 * tp / max(1, 2 * tp + fp + fn)
        return f1, tp, threshold
    model["threshold"] = max(thresholds, key=objective)
    digest = sha256(np.ascontiguousarray(features, dtype="<f8").tobytes() +
                    np.ascontiguousarray(labels, dtype="<i8").tobytes()).hexdigest()
    artifact = {
        "dataset_version": _DATASET_VERSION,
        "seed": seed, "train_role": 101, "calibration_role": 151, "test_role": 252,
        "train_scene_ids": [f"train-{i:03d}" for i in range(_TRAIN_SCENES)],
        "test_scene_ids": [f"test-{i:03d}" for i in range(_TEST_SCENES)],
        "calibration_examples": calibration,
        "training_digest_sha256": digest,
        "feature_names": list(_FEATURES),
        "estimator": "standardized class-balanced ridge classifier, validation-selected score threshold",
        "model": {k: v.tolist() if isinstance(v, np.ndarray) else v for k, v in model.items()},
        "training_examples": [
            {"scene_id": f"train-{idx:03d}", "features": feat.tolist(), "human": label}
            for idx, feat, label in records
        ],
    }
    return model, artifact


def _test_detector(model, sensor, ground_z, max_range, noise, seed):
    rows, errors = [], []
    tp = fp = tn = fn = 0
    heldout = []
    for idx in range(_TEST_SCENES):
        points, labels, human = _benchmark_case(sensor, ground_z, max_range, noise, seed, 252, idx)
        detected = _detect(points, model, ground_z)
        # Store held-out feature vectors, center, labels and scores separately
        # from compact GUI rows for independent classifier verification.
        candidates = _clusters(points, ground_z)
        heldout.append({
            "scene_id": f"test-{idx:03d}",
            "ground_truth_xy_m": human[:2].tolist() if human is not None else None,
            "candidates": [
                {"features": c["features"].tolist(), "center_xy_m": c["center"].tolist(),
                 "score": _score(model, c["features"]),
                 "majority_human_truth": bool(np.mean(labels[c["indices"]]) > .5)}
                for c in candidates
            ],
        })
        error = (float(np.linalg.norm(detected["center"] - human[:2]))
                 if human is not None and detected is not None else None)
        match = error is not None and error <= _MATCH_RADIUS_M
        if match:
            tp += 1
            errors.append(error)
        elif human is not None:
            fn += 1
            if detected is not None:  # wrong localization counts as FP and FN
                fp += 1
        elif detected is not None:
            fp += 1
        else:
            tn += 1
        rows.append({
            "scene_id": f"test-{idx:03d}",
            "human_present": human is not None,
            "detected": detected is not None,
            "localized": match,
            "localization_error_m": error,
            "point_count": len(points),
            "detected_score": detected["score"] if detected else None,
        })
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "synthetic_test_scenes": _TEST_SCENES,
        "synthetic_train_scenes": _TRAIN_SCENES,
        "synthetic_calibration_scenes": _CALIBRATION_SCENES,
        "detection_threshold": float(model["threshold"]),
        "precision": precision, "recall": recall,
        "f1_score": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "localized_scene_accuracy": (tp + tn) / _TEST_SCENES,
        "localization_rmse_m": math.sqrt(np.mean(np.square(errors))) if errors else None,
        "localization_match_radius_m": _MATCH_RADIUS_M,
        "true_positives": tp, "false_positives": fp,
        "true_negatives": tn, "false_negatives": fn,
    }, rows, heldout


def _point_payload(points, detection):
    selected = set(detection["indices"].tolist()) if detection is not None else set()
    return [{"x": float(p[0]), "y": float(p[1]), "z": float(p[2]),
             "label": "detected" if i in selected else "background"}
            for i, p in enumerate(points)]


def _native_connect(run_project, project, ue, position, angle):
    """Use existing Studio/native connect for RF evaluation at receiver position."""
    payload = deepcopy(project)
    payload.update(action="connect")
    payload["settings"] = {**payload.get("settings", {}), "beamAngle": float(angle)}
    for node in payload["nodes"]:
        if node["id"] == ue["id"]:
            node.update(x=float(position[0]), y=float(position[1]), z=float(position[2]))
    return run_project(payload)


def _receiver(human_position, receiver_height):
    return np.asarray(human_position) + np.array([0.0, 0.0, receiver_height])


def _beam_result(run_project, project, ue, human_position, estimate, ris_position, receiver_height):
    # Controller generates the command from observations ONLY.
    command = _azimuth(ris_position, estimate)
    # Separate phase-grid generation at the estimated (virtual) receiver.
    control = _native_connect(run_project, project, ue, estimate, command)
    # Evaluation knows ground truth, as an independent simulated RF environment.
    truth = _receiver(human_position, receiver_height)
    evaluation = _native_connect(run_project, project, ue, truth, command)
    ideal_angle = _azimuth(ris_position, truth)
    ideal = _native_connect(run_project, project, ue, truth, ideal_angle)
    result = evaluation["result"]
    return {
        "command_angle_deg": command, "target_angle_deg": ideal_angle,
        "angle_error_deg": _angle_error(command, ideal_angle),
        "estimated_snr_dB": result["snr_dB"], "ideal_snr_dB": ideal["result"]["snr_dB"],
        "pwr_dBm": result["pwr_dBm"],
        "channel_model_used": result.get("channel_model_used"),
        "channel_model_requested": result.get("channel_model_requested"),
        "channel_model_fallback_reason": result.get("channel_model_fallback_reason"),
        "applied_angle_deg": result["beam_angle"],
    }, control.get("phases")


def _codebook(step):
    count = int(math.ceil(360.0 / step))
    return -180.0 + np.arange(count) * (360.0 / count)


def _snap(angle, angles):
    idx = np.argmin(abs((angle - angles + 180.0) % 360.0 - 180.0))
    return float(angles[idx])


def _beam_features(detection, ris_position):
    """Observed centroid direction and shape; no true user coordinates."""
    dx, dy = detection["center"] - ris_position[:2]
    r = max(math.hypot(dx, dy), 1e-6)
    return np.r_[dx / r, dy / r, math.log1p(r), detection["features"]]


def _fit_beam_model(model, sensor, ground_z, max_range, noise, seed, ris_position, angles):
    """Actual ridge regression for circular target (sin/cos) before codebook selection."""
    records = []
    for i in range(84):
        points, _labels, target = _benchmark_case(sensor, ground_z, max_range, noise, seed, 303, 2*i)
        detection = _detect(points, model, ground_z)
        if detection is None or np.linalg.norm(detection["center"] - target[:2]) > _MATCH_RADIUS_M:
            continue
        if np.linalg.norm(target[:2] - ris_position[:2]) < 0.1:
            continue
        feature = _beam_features(detection, ris_position)
        angle = _azimuth(ris_position, target)
        rad = math.radians(angle)
        records.append((i, feature, [math.cos(rad), math.sin(rad)], angle))
    if len(records) < 8:
        raise ValidationError("Not enough detected synthetic cases to train beam model")
    x = np.array([r[1] for r in records])
    targets = np.array([r[2] for r in records])
    mean, scale = x.mean(axis=0), np.maximum(x.std(axis=0), 1e-8)
    z = np.column_stack([np.ones(len(x)), (x - mean) / scale])
    beta = np.linalg.solve(z.T @ z + np.diag([0.01] + [0.2] * x.shape[1]),
                           z.T @ targets)
    beam = {"mean": mean, "scale": scale, "weights": beta}
    return beam, {
        "estimator": "standardized ridge regression, unit circle target, nearest codebook",
        "train_role": 303, "heldout_role": 404,
        "feature_names": ["direction_cos", "direction_sin", "log_range"] + list(_FEATURES),
        "model": {k: v.tolist() for k, v in beam.items()},
        "training_examples": [
            {"scene_id": f"beam-train-{i:03d}", "features": v.tolist(),
             "target_cos_sin": target, "target_angle_deg": angle,
             "geometric_codebook_label_deg": _snap(angle, angles)}
            for i, v, target, angle in records
        ],
        "codebook_angles_deg": angles.tolist(),
    }


def _beam_predict(model, detection, ris_position, angles):
    feature = _beam_features(detection, ris_position)
    z = np.r_[1.0, (feature - model["mean"]) / model["scale"]]
    direction = z @ model["weights"]
    return _snap(math.degrees(math.atan2(direction[1], direction[0])), angles)


def _study_configuration(sensor, human, settings):
    """Shared configuration for synthetic LiDAR experiment sources."""
    from app.studio import _number, _options

    options = _options(settings)
    seed = options["seed"]
    sensor_pos, human_pos = map(_position, (sensor, human))
    # Ground plane is a known sensor/environment calibration, not a coordinate
    # inferred from (or copied from) the hidden human target.
    ground_z = _number(sensor["params"], "groundZ", 0.0, -100.0, 100.0)
    max_range = _number(sensor["params"], "range", 20.0, 2.0, 80.0)
    noise = _number(sensor["params"], "noiseStd", 0.025, 0.0, 0.25)
    height = _number(human["params"], "height", 1.7, 1.0, 2.5)
    receiver_height = _number(human["params"], "receiverHeight", 1.2, 0.3, 2.0)
    velocity_x = _number(human["params"], "velocityX", 0.35, -5, 5)
    velocity_y = _number(human["params"], "velocityY", 0.2, -5, 5)
    frames = _number(settings, "frames", 12, 2, 32, integer=True)
    interval = _number(settings, "frameInterval", .25, .1, 2.0)
    codebook_step = _number(settings, "codebookStep", 10.0, 5.0, 45.0)
    return {"sensor_pos": sensor_pos, "human_pos": human_pos,
            "ground_z": ground_z, "max_range": max_range, "noise": noise,
            "height": height, "receiver_height": receiver_height,
            "velocity_x": velocity_x, "velocity_y": velocity_y,
            "frames": frames, "interval": interval, "codebook_step": codebook_step,
            "seed": seed}


def _study_first_cloud(config):
    """Generate one unlabelled canvas observation with the legacy RNG stream."""
    points, _truth = _scene(config["sensor_pos"], config["human_pos"], config["ground_z"],
                            config["height"], config["max_range"], config["noise"],
                            _rng(config["seed"], 505))
    return points


def _study_detector(config, points):
    """Fit, calibrate, test and apply the detector using disjoint RNG streams."""
    sensor_pos, ground_z, max_range, noise, seed = (
        config[k] for k in ("sensor_pos", "ground_z", "max_range", "noise", "seed"))
    detector, artifact = _train_detector(sensor_pos, ground_z, max_range, noise, seed)
    detection_metrics, detector_rows, detector_test = _test_detector(
        detector, sensor_pos, ground_z, max_range, noise, seed)
    artifact["heldout_examples"] = detector_test
    artifact["generator_parameters"] = {
        "sensor_position_xyz_m": sensor_pos.tolist(), "ground_z_m": ground_z,
        "range_m": max_range, "noise_std_m": noise,
        "cluster_xy_radius_m": .24, "min_cluster_points": 12,
        "ground_rejection_height_m": .13, "match_radius_m": _MATCH_RADIUS_M,
        "benchmark_human_height_range_m": [1.38, 1.92],
    }
    return {"detector": detector, "artifact": artifact, "detection_metrics": detection_metrics,
            "detector_rows": detector_rows, "detection": _detect(points, detector, ground_z)}


def _evaluate_sensing(action, data, run_project, roles, config, points, trained, *, wired=False):
    """Evaluate only the connected detector and radio route; no hidden retraining."""
    from app.studio import _options

    if action not in {"lidar", "tracking", "ml-beam"}:
        raise ValidationError("Unsupported sensing action")
    nodes, settings = data["nodes"], data["settings"]
    options = _options(settings)
    sensor, human, ris, ue = (roles[k] for k in ("lidar", "human", "ris", "ue"))
    ris_pos = _position(ris)
    sensor_pos, human_pos, ground_z, max_range, noise, height, receiver_height = (
        config[k] for k in ("sensor_pos", "human_pos", "ground_z", "max_range", "noise",
                            "height", "receiver_height"))
    velocity_x, velocity_y, frames, interval, codebook_step, seed = (
        config[k] for k in ("velocity_x", "velocity_y", "frames", "interval", "codebook_step", "seed"))
    detector, artifact, detection_metrics, detector_rows, detection = (
        trained[k] for k in ("detector", "artifact", "detection_metrics", "detector_rows", "detection"))
    # Keep upstream model evidence immutable: evaluation attaches beam-model data.
    artifacts = {"detector": deepcopy(artifact)}
    warnings = [
        "Synthetic idealized point clouds (no physical rays, occlusion or real scan dataset); "
        "detection metrics are on disjoint generated train/calibration/test scenes only.",
        "The human represents a receiver carried at fixed height. Beam control uses observed "
        "points; native WaveFlow RF evaluation knows the true receiver geometry and estimates "
        "SNR, not measured receiver samples. Native phase preview is computed at estimated position.",
        ("The detector and radio route are consumed from connected component artifacts; "
         "temporal/held-out RF evaluation is a bounded batch." if wired else
         "The experimental sensor/controller path does not consume arbitrary graph edges; "
         "it uses selected AP/RIS/UE and human/LiDAR nodes."),
    ]
    if options["channel_model"] == "simris":
        warnings.append("Explicit beam commands use the native SimRIS-to-LightRIS fallback.")
    common = {
        **detection_metrics, "seed": seed, "dataset_version": _DATASET_VERSION,
        "scene_type": "synthetic", "range_m": max_range, "noise_std_m": noise,
        "receiver_height_m": receiver_height, "ground_z_m": ground_z,
    }
    project = {**data, "nodes": nodes, "settings": settings,
               "selection": {k: roles[k]["name"] for k in ("ap", "ris", "ue")}}
    chosen = {k: roles[k]["name"] for k in roles}
    result = {
        "action": action, "warnings": warnings, "selection": chosen,
        "point_cloud": _point_payload(points, detection), "artifacts": artifacts,
    }
    if action == "lidar":
        actual = {**common, "point_count": len(points), "detected": detection is not None,
                  "true_x_m": float(human_pos[0]), "true_y_m": float(human_pos[1])}
        if detection:
            estimate = np.r_[detection["center"], ground_z + receiver_height]
            beam, phases = _beam_result(run_project, project, ue, human_pos, estimate,
                                        ris_pos, receiver_height)
            actual.update(estimated_x_m=float(estimate[0]), estimated_y_m=float(estimate[1]),
                          detected_score=detection["score"],
                          scene_localization_error_m=float(np.linalg.norm(estimate[:2] - human_pos[:2])),
                          **beam)
            result["phases"] = phases
        else:
            warnings.append("No human candidate passed the classifier threshold; no beam command was issued.")
        return {**result, "result": actual, "rows": detector_rows}
    if action == "tracking":
        rows, last_angle, first_angle, phase = [], None, None, None
        channel_metadata = {}
        for frame in range(frames):
            t = frame * interval
            target = human_pos + np.array([velocity_x * t, velocity_y * t, 0.0])
            cloud, _ = _scene(sensor_pos, target, ground_z, height, max_range, noise, _rng(seed, 606, frame))
            candidate = _detect(cloud, detector, ground_z)
            estimate = np.r_[candidate["center"], ground_z + receiver_height] if candidate else None
            truth = _receiver(target, receiver_height)
            ideal_angle = _azimuth(ris_pos, truth)
            # A missed frame holds previous beam; at startup without detection there is no command.
            if candidate:
                last_angle = _azimuth(ris_pos, estimate)
                if first_angle is None:
                    first_angle = last_angle
                phase = _native_connect(run_project, project, ue, estimate, last_angle).get("phases")
            if last_angle is None:
                adaptive_snr = static_snr = None
            else:
                adaptive_snr = _native_connect(run_project, project, ue, truth, last_angle)["result"]["snr_dB"]
                static_snr = _native_connect(run_project, project, ue, truth, first_angle)["result"]["snr_dB"]
            ideal_rf = _native_connect(run_project, project, ue, truth, ideal_angle)["result"]
            ideal_snr = ideal_rf["snr_dB"]
            channel_metadata = {k: ideal_rf.get(k) for k in ("channel_model_used", "channel_model_requested",
                                                              "channel_model_fallback_reason")}
            rows.append({
                "frame": frame, "time_s": t, "x": frame, "y": adaptive_snr,
                "detected": candidate is not None, "held_previous": candidate is None and last_angle is not None,
                "true_x_m": float(target[0]), "true_y_m": float(target[1]),
                "estimated_x_m": float(estimate[0]) if estimate is not None else None,
                "estimated_y_m": float(estimate[1]) if estimate is not None else None,
                "localization_error_m": float(np.linalg.norm(estimate[:2]-target[:2])) if estimate is not None else None,
                "target_angle_deg": ideal_angle, "command_angle_deg": last_angle,
                "angle_error_deg": _angle_error(last_angle, ideal_angle) if last_angle is not None else None,
                "estimated_snr_dB": adaptive_snr, "static_snr_dB": static_snr, "ideal_snr_dB": ideal_snr,
            })
            if frame == frames - 1:
                result["point_cloud"] = _point_payload(cloud, candidate)
        active = [r for r in rows if r["estimated_snr_dB"] is not None]
        det_rows = [r for r in rows if r["detected"]]
        summary = {
            **common, "frames": frames, "frame_interval_s": interval,
            "detected_frames": len(det_rows), "command_frames": len(active),
            "tracking_detection_rate": len(det_rows) / frames,
            "mean_angle_error_deg": float(np.mean([r["angle_error_deg"] for r in active])) if active else None,
            "mean_localization_error_m": float(np.mean([r["localization_error_m"] for r in det_rows])) if det_rows else None,
            "mean_adaptive_snr_dB": float(np.mean([r["estimated_snr_dB"] for r in active])) if active else None,
            "mean_static_snr_dB": float(np.mean([r["static_snr_dB"] for r in active])) if active else None,
            "mean_ideal_snr_dB": float(np.mean([r["ideal_snr_dB"] for r in active])) if active else None,
            **channel_metadata,
        }
        if active:
            summary["mean_snr_gain_vs_static_dB"] = summary["mean_adaptive_snr_dB"] - summary["mean_static_snr_dB"]
        return {**result, "result": summary, "rows": rows, "trace": rows, "phases": phase}
    # ML beam codebook: independently generated held-out scenes; compare both
    # learned and geometry-only angle predictions against exhaustive native RF.
    angles = _codebook(codebook_step)
    beam_model, beam_artifact = _fit_beam_model(detector, sensor_pos, ground_z, max_range, noise,
                                                seed, ris_pos, angles)
    artifacts["beam_model"] = beam_artifact
    rows, heldout = [], []
    channel_metadata = {}
    geometry_clipped_total = 0
    phase_clipped_total = 0
    reoriented_cases = 0
    configured_normal = float(ris["params"].get("normalAngle", ris["params"].get("normal_angle_deg", 0.0)))
    for i in range(12):
        cloud, _labels, target = _benchmark_case(sensor_pos, ground_z, max_range, noise, seed, 404, 2*i)
        candidate = _detect(cloud, detector, ground_z)
        if np.linalg.norm(target[:2] - ris_pos[:2]) < 0.10:
            rows.append({"case": i, "detected": False, "reason": "coincident horizontal target and RIS"})
            continue
        truth = _receiver(target, receiver_height)
        target_angle = _azimuth(ris_pos, truth)
        row = {
            "case": i, "x": i, "scene_id": f"beam-test-{i:03d}",
            "true_x_m": float(target[0]), "true_y_m": float(target[1]),
            "target_angle_deg": target_angle, "detected": candidate is not None,
        }
        # Exhaustive codebook scores are independent held-out oracle labels.
        scores, applied_angles, rf_normals, phase_clamps = {}, {}, {}, {}
        for a in angles:
            rf = _native_connect(run_project, project, ue, truth, a)["result"]
            scores[float(a)] = rf["snr_dB"]
            applied_angles[float(a)] = float(rf["beam_angle"])
            rf_normals[float(a)] = float(rf["ris_normal_angle_deg"])
            phase_clamps[float(a)] = bool(rf.get("fov_clamped", False))
            channel_metadata = {k: rf.get(k) for k in ("channel_model_used", "channel_model_requested",
                                                      "channel_model_fallback_reason")}
        oracle_angle = max(scores, key=scores.get)
        oracle_snr = scores[oracle_angle]
        geometry_clipped = sum(_angle_error(a, applied_angles[a]) > .01 for a in scores)
        phase_clipped = sum(phase_clamps.values())
        reoriented = any(_angle_error(configured_normal, n) > .01 for n in rf_normals.values())
        distinct_applied = len({round((a + 180) % 360 - 180, 7) for a in applied_angles.values()})
        geometry_clipped_total += geometry_clipped
        phase_clipped_total += phase_clipped
        reoriented_cases += int(reoriented)
        row.update(
            oracle_angle_deg=oracle_angle, oracle_snr_dB=oracle_snr,
            oracle_applied_angle_deg=applied_angles[oracle_angle],
            geometry_clipped_codebook_commands=geometry_clipped,
            phase_fov_clipped_codebook_commands=phase_clipped,
            distinct_applied_angles=distinct_applied,
            native_normal_reoriented=reoriented,
        )
        heldout_case = {
            "scene_id": row["scene_id"], "truth_xyz_m": truth.tolist(),
            "observed_features": _beam_features(candidate, ris_pos).tolist() if candidate is not None else None,
            "codebook_snr_dB": [scores[float(angle)] for angle in angles],
            "applied_beam_angles_deg": [applied_angles[float(angle)] for angle in angles],
            "native_ris_normals_deg": [rf_normals[float(angle)] for angle in angles],
            "phase_fov_clamped": [phase_clamps[float(angle)] for angle in angles],
        }
        heldout.append(heldout_case)
        if candidate is not None:
            geom = _snap(_azimuth(ris_pos, candidate["center"]), angles)
            pred = _beam_predict(beam_model, candidate, ris_pos, angles)
            row.update(
                estimated_x_m=float(candidate["center"][0]), estimated_y_m=float(candidate["center"][1]),
                ml_angle_deg=pred, geometry_angle_deg=geom,
                ml_applied_angle_deg=applied_angles[pred],
                geometry_applied_angle_deg=applied_angles[geom],
                ml_geometry_fov_clipped=_angle_error(pred, applied_angles[pred]) > .01,
                geometry_fov_clipped=_angle_error(geom, applied_angles[geom]) > .01,
                ml_snr_dB=scores[pred], geometry_snr_dB=scores[geom], y=scores[pred],
                ml_regret_dB=oracle_snr - scores[pred],
                geometry_regret_dB=oracle_snr - scores[geom],
                ml_angle_error_deg=_angle_error(pred, target_angle),
                geometry_angle_error_deg=_angle_error(geom, target_angle),
            )
        rows.append(row)
    beam_artifact["heldout_examples"] = heldout
    active = [r for r in rows if "ml_snr_dB" in r]
    summary = {
        **common, "heldout_beam_cases": len(rows), "evaluated_beam_cases": len(active),
        "beam_train_cases": len(beam_artifact["training_examples"]),
        "codebook_size": len(angles), "exhaustive_rf_probes_per_case": len(angles),
        "ml_probes_for_selection": 0, "geometry_probes_for_selection": 0,
        "codebook_kind": "360-degree requested command-codebook (native FOV handling)",
        "configured_ris_normal_deg": configured_normal,
        "geometry_clipped_codebook_commands_total": geometry_clipped_total,
        "phase_fov_clipped_codebook_commands_total": phase_clipped_total,
        "native_normal_reoriented_cases": reoriented_cases,
        **channel_metadata,
    }
    if active:
        for metric in ("ml_snr_dB", "geometry_snr_dB", "oracle_snr_dB", "ml_regret_dB",
                       "geometry_regret_dB", "ml_angle_error_deg", "geometry_angle_error_deg"):
            summary["mean_" + metric] = float(np.mean([r[metric] for r in active]))
        summary["ml_oracle_match_rate"] = float(np.mean([r["ml_regret_dB"] < 1e-9 for r in active]))
        summary["geometry_oracle_match_rate"] = float(np.mean([r["geometry_regret_dB"] < 1e-9 for r in active]))
    warnings.append("ML and geometry codebook choices are evaluated on identical held-out RF score tables. "
                    "Exhaustive RF evaluations are benchmark-only; ML need not outperform geometry.")
    warnings.append("The exhaustive baseline spans 360° of requested commands, not 36 distinct hardware-valid "
                    "beams. Native connect may clip commands/phase deflection to FOV and auto-reorient the RIS "
                    "normal using true receiver geometry. Per-case applied angles and clipping counts are exported. "
                    "This is a shared-model software benchmark, not fixed-panel physical beam calibration.")
    return {**result, "result": summary, "rows": rows, "trace": [r for r in rows if "y" in r]}



def run_sensing(action, data, run_project):
    """Run one bounded synthetic LiDAR, tracking, or learned-beam experiment."""
    from app.studio import _project, _select

    if action not in {"lidar", "tracking", "ml-beam"}:
        raise ValidationError("Unsupported sensing action")
    nodes, _edges, settings, selection = _project(data)
    roles = {}
    for kind in ("ap", "ris", "ue", "lidar", "human"):
        name = _select(nodes, selection, kind)
        roles[kind] = next(n for n in nodes if n["name"] == name)
    config = _study_configuration(roles["lidar"], roles["human"], settings)
    points = _study_first_cloud(config)
    trained = _study_detector(config, points)
    return _evaluate_sensing(action, {**data, "nodes": nodes, "settings": settings},
                             run_project, roles, config, points, trained)

"""Executed synthetic sensing templates with independent reference checks.

These tests verify reproducibility, arithmetic and leakage controls for the
declared synthetic experiment only. They do NOT establish real LiDAR accuracy
or calibration against physical over-the-air measurements.
"""
from copy import deepcopy
import math

import numpy as np
import pytest

pytest.importorskip("flask")
from app.studio import _json_safe, run_project
from app.studio_sensing import run_sensing
from app.validators import ValidationError


@pytest.fixture(scope="module")
def project():
    nodes = [
        ("AP1", "ap", (0, 2, 1.2), {"freqGHz": 5.8, "powerDbm": 20, "bandwidthMHz": 20}),
        ("RIS1", "ris", (5, 2, 1.2), {"freqGHz": 5.8, "arraySize": 16, "bits": 2,
                                      "normalAngle": 90, "maxAngle": 90}),
        ("UE1", "ue", (8, 8, 1.2), {"noiseFigureDb": 5}),
        ("Human1", "human", (8, 8, 0), {"height": 1.7, "receiverHeight": 1.2,
                                        "velocityX": 1.2, "velocityY": 0}),
        ("Lidar1", "lidar", (2, 3, 1.2), {"range": 20, "noiseStd": 0.025, "groundZ": 0}),
    ]
    return {
        "nodes": [dict(id=n, name=n, type=k, x=x, y=y, z=z, params=p)
                  for n, k, (x, y, z), p in nodes],
        "edges": [], "settings": {"engine": "lightris", "seed": 42, "frames": 12,
                                  "frameInterval": .25, "codebookStep": 10},
        "selection": {"ap": "AP1", "ris": "RIS1", "ue": "UE1", "human": "Human1", "lidar": "Lidar1"},
    }


@pytest.fixture(scope="module")
def lidar(project):
    return run_sensing("lidar", project, run_project)


@pytest.fixture(scope="module")
def tracking(project):
    return run_sensing("tracking", project, run_project)


@pytest.fixture(scope="module")
def ml(project):
    return run_sensing("ml-beam", project, run_project)


def test_fixed_seed_reproduces_measurements_models_and_report(project, lidar):
    assert _json_safe(run_sensing("lidar", project, run_project)) == _json_safe(lidar)
    assert lidar["result"]["scene_type"] == "synthetic"
    assert len(lidar["point_cloud"]) == lidar["result"]["point_count"]
    assert {p["label"] for p in lidar["point_cloud"]} == {"detected", "background"}
    assert len(lidar["artifacts"]["detector"]["training_digest_sha256"]) == 64
    assert lidar["phases"]["grid_size"] == 16
    assert len(lidar["phases"]["phase_grid"]["quantized_deg"]) == 16


def test_no_split_overlap_and_independent_classifier_scoring(lidar):
    artifact = lidar["artifacts"]["detector"]
    assert len({artifact[k] for k in ("train_role", "calibration_role", "test_role")}) == 3
    train_ids = {r["scene_id"] for r in artifact["training_examples"]}
    cal_ids = {r["scene_id"] for r in artifact["calibration_examples"]}
    test_ids = {r["scene_id"] for r in artifact["heldout_examples"]}
    assert train_ids.isdisjoint(cal_ids) and train_ids.isdisjoint(test_ids)
    assert cal_ids.isdisjoint(test_ids)
    assert len(cal_ids) == len(test_ids) == 36
    # Independently evaluate saved model weights against held-out feature
    # vectors, without ground truth until matching/metric computation.
    model = artifact["model"]
    mean, scale, w, threshold = (np.array(model["mean"]), np.array(model["scale"]),
                                 np.array(model["weights"]), model["threshold"])
    tp = fp = fn = tn = 0
    errors = []
    for record in artifact["heldout_examples"]:
        got = []
        for c in record["candidates"]:
            score = w[0] + ((np.array(c["features"]) - mean) / scale) @ w[1:]
            assert score == pytest.approx(c["score"], abs=1e-10)
            if score >= threshold:
                got.append((score, c["center_xy_m"]))
        target = record["ground_truth_xy_m"]
        estimate = max(got, key=lambda pair: pair[0])[1] if got else None
        error = math.dist(target, estimate) if target is not None and estimate is not None else None
        if error is not None and error <= .5:
            tp += 1
            errors.append(error)
        elif target is not None:
            fn += 1
            if estimate is not None:
                fp += 1
        elif estimate is not None:
            fp += 1
        else:
            tn += 1
    r = lidar["result"]
    assert (tp, fp, tn, fn) == tuple(r[k] for k in ("true_positives", "false_positives",
                                                    "true_negatives", "false_negatives"))
    assert r["f1_score"] == pytest.approx(2*tp/(2*tp+fp+fn))
    assert r["localization_rmse_m"] == pytest.approx(math.sqrt(np.mean(np.square(errors))))
    assert r["f1_score"] >= .70
    assert r["localization_rmse_m"] <= .25


def test_lidar_geometry_and_phase_control_are_observational(project, lidar):
    r = lidar["result"]
    observed = [p for p in lidar["point_cloud"] if p["label"] == "detected"]
    xy = np.median([[p["x"], p["y"]] for p in observed], axis=0)
    azimuth = math.degrees(math.atan2(xy[1] - 2, xy[0] - 5))
    truth = math.degrees(math.atan2(8 - 2, 8 - 5))
    assert r["estimated_x_m"] == pytest.approx(xy[0])
    assert r["estimated_y_m"] == pytest.approx(xy[1])
    assert r["command_angle_deg"] == pytest.approx(azimuth)
    assert r["target_angle_deg"] == pytest.approx(truth)
    assert r["angle_error_deg"] == pytest.approx(abs(azimuth-truth))
    assert r["scene_localization_error_m"] == pytest.approx(math.dist(xy, [8,8]))
    assert r["scene_localization_error_m"] <= .25
    assert r["angle_error_deg"] <= 2.0
    # Independently run native connect at the observed virtual receiver
    # to verify that phases are generated from the estimated geometry.
    control = deepcopy(project)
    control["nodes"][2].update(x=float(xy[0]), y=float(xy[1]))
    control["settings"]["beamAngle"] = azimuth
    native = run_project({**control, "action": "connect"})
    assert _json_safe(native["phases"]) == _json_safe(lidar["phases"])
    # RF evaluation separately uses the actual receiver, same beam.
    evaluation = deepcopy(project)
    evaluation["settings"]["beamAngle"] = azimuth
    result = run_project({**evaluation, "action": "connect"})["result"]
    assert r["estimated_snr_dB"] == pytest.approx(result["snr_dB"])


def test_tracking_trajectory_and_adaptive_vs_static(tracking):
    r, rows = tracking["result"], tracking["rows"]
    assert len(rows) == r["frames"] == 12
    assert r["detected_frames"] >= 10
    for i, frame in enumerate(rows):
        assert frame["time_s"] == pytest.approx(i*.25)
        assert frame["true_x_m"] == pytest.approx(8 + 1.2*i*.25)
        assert frame["true_y_m"] == 8
        angle = math.degrees(math.atan2(6, frame["true_x_m"] - 5))
        assert frame["target_angle_deg"] == pytest.approx(angle)
        if frame["detected"]:
            command = math.degrees(math.atan2(frame["estimated_y_m"] - 2,
                                              frame["estimated_x_m"] - 5))
            assert frame["command_angle_deg"] == pytest.approx(command)
    active = [row for row in rows if row["estimated_snr_dB"] is not None]
    assert r["mean_adaptive_snr_dB"] == pytest.approx(np.mean([row["estimated_snr_dB"] for row in active]))
    assert r["mean_snr_gain_vs_static_dB"] == pytest.approx(
        r["mean_adaptive_snr_dB"] - r["mean_static_snr_dB"]
    )
    assert r["mean_angle_error_deg"] <= 2
    assert abs(r["mean_adaptive_snr_dB"] - r["mean_ideal_snr_dB"]) <= 1


def test_learned_predictions_and_exhaustive_baseline_recompute_independently(project, ml):
    r = ml["result"]
    art = ml["artifacts"]["beam_model"]
    assert r["evaluated_beam_cases"] >= 8
    assert art["train_role"] != art["heldout_role"]
    assert {row["scene_id"] for row in art["training_examples"]}.isdisjoint(
        row["scene_id"] for row in art["heldout_examples"])
    model = art["model"]
    angles = np.array(art["codebook_angles_deg"])
    assert len(angles) == r["exhaustive_rf_probes_per_case"] == 36
    assert r["ml_probes_for_selection"] == r["geometry_probes_for_selection"] == 0
    assert r["mean_ml_regret_dB"] <= 3
    assert r["mean_ml_angle_error_deg"] <= 15
    table = {row["scene_id"]: row for row in ml["rows"]}
    total_geometry_clipped = total_phase_clamped = 0
    for record in art["heldout_examples"]:
        scores = np.array(record["codebook_snr_dB"])
        row = table[record["scene_id"]]
        assert row["oracle_snr_dB"] == pytest.approx(scores.max())
        assert len(scores) == len(angles)
        applied = np.array(record["applied_beam_angles_deg"])
        clipped = abs((angles - applied + 180) % 360 - 180) > .01
        assert row["geometry_clipped_codebook_commands"] == int(np.sum(clipped))
        assert row["phase_fov_clipped_codebook_commands"] == sum(record["phase_fov_clamped"])
        total_geometry_clipped += int(np.sum(clipped))
        total_phase_clamped += sum(record["phase_fov_clamped"])
        assert row["distinct_applied_angles"] <= len(angles)
        if record["observed_features"] is None:
            continue
        direction = np.r_[1.0, (np.array(record["observed_features"])-np.array(model["mean"]))
                           / np.array(model["scale"])] @ np.array(model["weights"])
        pred = math.degrees(math.atan2(direction[1], direction[0]))
        idx = np.argmin(abs((pred - angles + 180) % 360 - 180))
        assert row["ml_angle_deg"] == pytest.approx(angles[idx])
        assert row["ml_snr_dB"] == pytest.approx(scores[idx])
        assert row["ml_applied_angle_deg"] == pytest.approx(applied[idx])
        assert row["ml_regret_dB"] == pytest.approx(scores.max()-scores[idx])
        assert row["ml_regret_dB"] >= 0
    assert r["geometry_clipped_codebook_commands_total"] == total_geometry_clipped
    assert r["phase_fov_clipped_codebook_commands_total"] == total_phase_clamped
    assert "requested command" in r["codebook_kind"]
    # Independent native calculation for the entire first held-out codebook.
    record = art["heldout_examples"][0]
    p = deepcopy(project)
    p["nodes"][2].update(dict(zip(("x", "y", "z"), record["truth_xyz_m"])))
    for i, angle in enumerate(angles):
        p["settings"]["beamAngle"] = float(angle)
        score = run_project({**p, "action": "connect"})["result"]["snr_dB"]
        assert score == pytest.approx(record["codebook_snr_dB"][i])


def test_explicit_beams_report_engine_fallback(project):
    p = deepcopy(project)
    p["settings"]["engine"] = "simris"
    r = run_sensing("lidar", p, run_project)["result"]
    assert r["channel_model_requested"] == "simris"
    assert r["channel_model_used"] == "lightris"
    assert r["channel_model_fallback_reason"]


@pytest.mark.parametrize("settings", [{"frames": 1}, {"frameInterval": 0},
                                      {"codebookStep": -1}, {"seed": -1}])
def test_sensing_invalid_settings_rejected(project, settings):
    p = deepcopy(project)
    p["settings"].update(settings)
    with pytest.raises(ValidationError):
        run_sensing("tracking", p, run_project)


def test_missing_human_node_rejected(project):
    p = deepcopy(project)
    p["nodes"] = [n for n in p["nodes"] if n["type"] != "human"]
    with pytest.raises(ValidationError):
        run_sensing("lidar", p, run_project)

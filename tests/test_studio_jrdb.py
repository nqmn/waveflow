"""Synthetic unit fixtures verify the importer and math, not JRDB performance.

No authentic JRDB samples or annotations are distributed in these tests.
"""
from copy import deepcopy
import json

import numpy as np
import pytest

from app.studio_jrdb import (LICENSE, SCHEMA, SOURCE_URL, _parse_dataset,
                             _phase_command, _setup_rf, _to_world, run_jrdb_human)
from app.validators import ValidationError


def _frame(sequence, frame_id, seed, human_x=4., human_y=4., pose_yaw=0):
    rng = np.random.default_rng(seed)
    # Invented slender and broad clusters, known exact centers.
    people = np.c_[rng.uniform(human_x-.12,human_x+.12,80),
                   rng.uniform(human_y-.12,human_y+.12,80),
                   rng.uniform(.15,1.85,80)]
    clutter = np.c_[rng.uniform(-2.4,-1.6,70),
                    rng.uniform(3.6,4.4,70),
                    rng.uniform(.1,.65,70)]
    floor = np.c_[rng.uniform(-4,8,50), rng.uniform(0,8,50), np.zeros(50)]
    return {
        "sequence": sequence, "frame_id": frame_id, "points": np.r_[people,clutter,floor].tolist(),
        "boxes": [{"center":[human_x,human_y,1.0],"size":[.5,.5,2.],"yaw_deg":15.}],
        "sensor_to_world":{"translation_m":[2.,3.,.2],"yaw_deg":pose_yaw},
        "ground_z_m":0.,
    }


def synthetic_project():
    # Explicitly synthetic stand-in for schema test; not a real dataset claim.
    data = {"schema": SCHEMA, "source": "JRDB", "source_kind":"analytical-fixture", "source_url": SOURCE_URL, "license": LICENSE,
            "sequence_split":{"train":["train_scene"],"test":["test_scene"]},
            "frames":[_frame("train_scene","00",0), _frame("train_scene","01",1,4.2),
                      _frame("test_scene","00",4,4.5), _frame("test_scene","01",5,5.2)]}
    return {"nodes":[{"id":"AP1","name":"AP1","type":"ap","x":0,"y":5,"z":1.2,"params":{"freqGHz":5.8}},
                     {"id":"RIS1","name":"RIS1","type":"ris","x":5,"y":2,"z":1.2,
                      "params":{"freqGHz":5.8,"arraySize":8,"bits":2,"normalAngle":90,"maxAngle":90}},
                     {"id":"UE1","name":"UE1","type":"ue","x":8,"y":8,"z":1.2,"params":{}}],
            "edges":[],"settings":{},"selection":{"ap":"AP1","ris":"RIS1","ue":"UE1"},
            "dataset":data}


@pytest.fixture
def project():
    return synthetic_project()


def test_missing_is_honest():
    run = run_jrdb_human({})
    assert run["result"]["data_status"] == "missing"
    assert not run["result"]["dataset_ready"] and not run["result"]["evaluated"]
    assert "rows" not in run and "phases" not in run


def test_import_train_evaluate_phase_and_reproducibility(project):
    output = run_jrdb_human(project)
    result = output["result"]
    assert not result["dataset_ready"] and result["evaluated"] and not result["source_provenance_verified"]
    assert result["data_status"] == "analytical-fixture"
    assert result["sequence_overlap_count"] == 0
    assert result["train_frame_count"] == result["test_frame_count"] == 2
    assert result["train_positive_count"] == result["train_negative_count"] == 2
    assert result["true_positives"] == 2 and result["false_positives"] == result["false_negatives"] == 0
    assert result["f1_score"] == 1
    assert result["phase_commands"] == 2 and result["invalid_phase_count"] == 0
    assert result["phase_error_bounded"] and result["max_ideal_focus_error_dB"] < 1e-8
    assert len(output["point_cloud"]) == 200
    for row, frame in zip(output["rows"], project["dataset"]["frames"][2:]):
        assert abs(row["estimated_x_m"] - (frame["boxes"][0]["center"][0]+2)) < .15
        assert row["quantized_at_truth_dB"] <= 1e-9
    assert output == run_jrdb_human(project)
    json.dumps(output, allow_nan=False)


def test_holdout_annotations_dont_change_training_predictions_and_command(project):
    before = run_jrdb_human(project)
    altered = deepcopy(project)
    for f in altered["dataset"]["frames"][2:]:
        f["boxes"] = []
    after = run_jrdb_human(altered)
    assert before["artifacts"]["detector_model"] == after["artifacts"]["detector_model"]
    assert before["point_cloud"] == after["point_cloud"]
    assert before["phases"] == after["phases"]
    for a,b in zip(before["rows"],after["rows"]):
        for k in ("estimated_x_m","estimated_y_m","estimated_z_m","classifier_score",
                  "requested_angle_deg","quantized_at_estimate_dB"):
            assert a[k] == b[k]
    assert after["result"]["true_positives"] == 0
    assert after["result"]["false_positives"] == 2


def test_overlapping_sequences_and_exact_duplicate_cloud_rejected(project):
    project["dataset"]["sequence_split"]["test"].append("train_scene")
    with pytest.raises(ValidationError, match="sequence leakage"):
        run_jrdb_human(project)
    project["dataset"]["sequence_split"]["test"].remove("train_scene")
    project["dataset"]["frames"][2]["points"] = project["dataset"]["frames"][0]["points"][::-1]
    with pytest.raises(ValidationError, match="identical point cloud"):
        run_jrdb_human(project)


def test_bad_provenance_and_nonfinite_point_rejected(project):
    project["dataset"]["source_url"] = 42
    with pytest.raises(ValidationError, match="official JRDB"):
        run_jrdb_human(project)
    project["dataset"]["source_url"] = SOURCE_URL
    project["dataset"]["frames"][0]["points"][0][0] = float("nan")
    with pytest.raises(ValidationError, match="point XYZ"):
        run_jrdb_human(project)


def test_insufficient_training_classes_is_error(project):
    for f in project["dataset"]["frames"][:2]:
        f["boxes"] = []
    with pytest.raises(ValidationError, match="two positive"):
        run_jrdb_human(project)


def test_world_rotation_is_independent_known_geometry():
    frame = {"translation":np.array([10,20,30]),"yaw_deg":90}
    np.testing.assert_allclose(_to_world(np.array([1,2,3]), frame), [8,21,33], atol=1e-9)


def test_fixed_normal_gating_and_known_phase_formula(project):
    rf = _setup_rf(project)
    estimate = np.array([7.,8.,1.2])
    result, phases = _phase_command(rf,estimate,estimate)
    assert result["steering_allowed"] and result["ideal_at_estimate_dB"] == pytest.approx(0,abs=1e-10)
    q = np.asarray(phases["phase_grid"]["quantized_deg"])
    np.testing.assert_allclose(q / 90, np.rint(q / 90), atol=1e-10)
    # Direct scalar superposition using explicit phased paths; no core helper.
    direction = (estimate - rf["origin"])/np.linalg.norm(estimate-rf["origin"])
    values = [np.exp(1j*(np.radians(phase) + rf["k"] * np.dot(pos,rf["u_in"]+direction)))
              for pos,phase in zip(rf["elements"],q.ravel())]
    assert result["quantized_at_truth_dB"] == pytest.approx(20*np.log10(abs(sum(values)/len(values))),abs=1e-9)
    blocked, phase = _phase_command(rf,np.array([7.,-1.,1.2]))
    assert not blocked["steering_allowed"] and phase is None


def test_all_blocked_does_not_fabricate_phase_checks(project):
    project["nodes"][1]["params"]["normalAngle"]=-90
    out=run_jrdb_human(project)
    assert out["result"]["phase_commands"] == 0
    assert out["result"]["fov_blocked_commands"] == 2
    assert out["result"]["invalid_phase_count"] is None
    assert "phases" not in out


def test_convert_ascii_binary_pcd_and_labels(tmp_path):
    from pathlib import Path
    from runpy import run_path
    convert = run_path(str(Path(__file__).resolve().parents[1]/"tools"/"jrdb_to_waveflow.py"))["convert"]

    dataset = synthetic_project()["dataset"]
    def write_pcd(file, points, binary):
        header = (f"VERSION .7\nFIELDS x y z intensity\nSIZE 4 4 4 4\nTYPE F F F F\nCOUNT 1 1 1 1\n"
                  f"WIDTH {len(points)}\nHEIGHT 1\nPOINTS {len(points)}\nDATA {'binary' if binary else 'ascii'}\n")
        p=np.c_[np.array(points),np.zeros(len(points))]
        with file.open("wb") as f:
            f.write(header.encode())
            if binary:
                f.write(p.astype("<f4").tobytes())
            else:
                f.write("\n".join(" ".join(map(str, row)) for row in p).encode())

    manifest={"source_kind":"analytical-fixture","calibration_note":"Invented identity transforms, converter unit test only",
              "sequence_split":dataset["sequence_split"],"frames":[]}
    for i,frame in enumerate(dataset["frames"]):
        p=tmp_path/f"cloud{i}.pcd"
        write_pcd(p,frame["points"],i%2==0)
        label=tmp_path/f"labels{i}.json"
        b=frame["boxes"][0]
        label.write_text(json.dumps({"labels":{p.name:[{"label_id":"pedestrian:1","box":{
             "cx":b["center"][0],"cy":b["center"][1],"cz":b["center"][2],
             "l":b["size"][0],"w":b["size"][1],"h":b["size"][2],
             "rot_z":np.radians(b["yaw_deg"])}}]}}))
        manifest["frames"].append({"sequence":frame["sequence"],"frame_id":frame["frame_id"],
                                  "clouds":[{"file":p.name,"rotation_rpy_deg":[0,0,0],"translation_m":[0,0,0]}],
                                  "label_file":label.name,"label_key":p.name,
                                  "sensor_to_world":frame["sensor_to_world"],"ground_z_m":frame["ground_z_m"]})
    converted=convert(tmp_path,manifest)
    assert converted["source_kind"]=="analytical-fixture"
    assert len(converted["conversion"]["provenance"])==4
    run=run_jrdb_human({**synthetic_project(),"dataset":converted})
    assert run["result"]["data_status"]=="analytical-fixture"
    assert run["result"]["phase_commands"]==2
    assert run["result"]["f1_score"]==1

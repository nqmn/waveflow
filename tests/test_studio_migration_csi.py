"""CSI evaluation consumes the actual wired artifacts, not a template replay."""
from copy import deepcopy
from pathlib import Path
import json

import pytest

pytest.importorskip("flask")
pytest.importorskip("sklearn")

from app.studio import run_project
from app.studio_graph_research_csi import migrate
from app.validators import ValidationError


def _project(slug):
    source = Path(__file__).resolve().parents[1] / "app" / "reference_templates" / (slug + ".json")
    template = json.loads(source.read_text())
    project, result = migrate(template["project"], template["action"])
    return {**project, "action": "graph-run"}, result


def _nodes(project):
    return {n["id"]: n for n in project["nodes"]}


def _result(run, ident):
    return next(n for n in run["graph"]["nodes"] if n["id"] == ident)["outputs"]["sensor-out"]["value"]


def _edge(source, target, source_handle, target_handle):
    return {"id": source + "-" + target + "-" + target_handle,
            "source": source, "target": target,
            "sourceHandle": source_handle, "targetHandle": target_handle}


def _different_capture(project):
    nodes = _nodes(project)
    other = deepcopy(nodes["GEN1"])
    other.update(id="GEN2", name="GEN2")
    other["params"]["speedMps"] *= 2
    project["nodes"].append(other)


def test_csi_policy_uses_wired_predictor_choice():
    p, ident = _project("18-csi-basic")
    base = _result(run_project(p), ident)
    _nodes(p)["PRED1"]["params"]["algorithm"] = "decision-tree"
    other = _result(run_project(p), ident)
    assert base["result"]["algorithm"] == "ridge"
    assert other["result"]["algorithm"] == "decision-tree"
    assert other["result"]["dataset_fingerprint"] == base["result"]["dataset_fingerprint"]
    assert other["result"]["nmse"] != base["result"]["nmse"]
    assert other["trace"] != base["trace"]


def test_csi_policy_rejects_prediction_from_different_capture():
    p, ident = _project("18-csi-basic")
    _different_capture(p)
    nodes = _nodes(p)
    prep = deepcopy(nodes["FEAT1"])
    pred = deepcopy(nodes["PRED1"])
    prep.update(id="FEAT2", name="FEAT2")
    pred.update(id="PRED2", name="PRED2")
    p["nodes"].extend([prep, pred])
    p["edges"] = [e for e in p["edges"]
                  if not (e["target"] == ident and e["targetHandle"] == "control-in")]
    p["edges"].extend([
        _edge("GEN2", "FEAT2", "sensor-out", "sensor-in"),
        _edge("FEAT2", "PRED2", "ml-out", "ml-in"),
        _edge("PRED2", ident, "control-out", "control-in"),
    ])
    with pytest.raises(ValidationError, match="exact wired dataset"):
        run_project(p)


def test_csi_policy_rejects_mismatched_raw_capture():
    p, ident = _project("18-csi-basic")
    _different_capture(p)
    p["edges"] = [e for e in p["edges"]
                  if not (e["target"] == ident and e["targetHandle"] == "sensor-in")]
    p["edges"].append(_edge("GEN2", ident, "sensor-out", "sensor-in"))
    with pytest.raises(ValidationError, match="Raw CSI input does not reproduce"):
        run_project(p)


@pytest.mark.parametrize("change", ["remove", "features", "holdout"])
def test_csi_lidar_requires_true_same_holdout_ablation(change):
    p, ident = _project("21-csi-lidar")
    nodes = _nodes(p)
    if change == "remove":
        p["edges"] = [e for e in p["edges"] if e["targetHandle"] != "control-baseline-in"]
        pattern = "separate CSI-only comparator"
    elif change == "features":
        nodes["CSIOnly1"]["params"]["features"] = nodes["PRED1"]["params"]["features"]
        pattern = "remove only LiDAR features"
    else:
        nodes["CSIOnly1"]["params"]["testFraction"] = .5
        pattern = "exact same holdout"
    with pytest.raises(ValidationError, match=pattern):
        run_project(p)


def test_csi_policy_does_not_certify_frozen_inference_as_held_out_training():
    p, ident = _project("18-csi-basic")
    report = _result(run_project(p), ident)
    p["predictor_models"] = {"PRED1": report["artifacts"]["model"]}
    _nodes(p)["PRED1"]["params"]["mode"] = "predict"
    with pytest.raises(ValidationError, match="held-out training"):
        run_project(p)

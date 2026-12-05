"""Wire-dependence regression tests for the migrated sensor research graph."""
from copy import deepcopy

import pytest

pytest.importorskip("flask")
from app.studio import run_project
from app.studio_graph_research_sensing import migrate
from app.studio_templates import get_legacy_template
from app.validators import ValidationError


def _project(slug):
    t = get_legacy_template(slug)
    p, result_id = migrate(t["project"], t["action"])
    p["action"] = "graph-run"
    return p, result_id


def _result(graph, ident):
    return next(n["outputs"]["sensor-out"]["value"] for n in graph["graph"]["nodes"]
                if n["id"] == ident)


def test_sensing_evaluation_consumes_single_connected_detector(monkeypatch):
    import app.studio_graph_research_sensing as research

    calls = []
    original = research._study_detector

    def counted(config, points):
        calls.append(len(points))
        return original(config, points)

    monkeypatch.setattr(research, "_study_detector", counted)
    p, ident = _project("06-dynamic-tracking")
    next(n for n in p["nodes"] if n["id"] == ident)["params"]["frames"] = 3
    graph = run_project(p)
    result = _result(graph, ident)
    detector = _result(graph, "DET1")
    assert calls == [len(detector["scene"]["points_xyz_m"])]
    assert result["result"]["frames"] == len(result["rows"]) == 3
    assert result["artifacts"]["detector"] == detector["trained"]["artifact"]
    # The result requires the connected detector independently of the RF wire.
    p["edges"] = [e for e in p["edges"] if e["source"] != "DET1"]
    with pytest.raises(ValidationError, match="calibrated-lidar-study"):
        run_project(p)


def test_sensing_detector_rejects_wrong_artifact_even_with_matching_port_domain():
    p, ident = _project("05-lidar-human")
    # A wire carrying real RF metrics still cannot stand in for cloud/model data.
    next(e for e in p["edges"] if e["target"] == "DET1")["source"] = "UE1"
    with pytest.raises(ValidationError, match="synthetic-lidar-study"):
        run_project(p)


def test_isac_consumes_connected_timed_observations_without_hidden_resampling(monkeypatch):
    import app.studio_sigma2026 as kernels

    p, ident = _project("16-sigma-isac")
    next(n for n in p["nodes"] if n["id"] == "TRAJ1")["params"]["frames"] = 2
    # The graph source series use their imported kernels independently. The
    # analysis stage must consume their observations, not regenerate sensors.
    def unexpected(*args, **kwargs):
        raise AssertionError("Evaluator attempted to regenerate connected observations")

    monkeypatch.setattr(kernels, "_lidar_observation", unexpected)
    monkeypatch.setattr(kernels, "_radar_observation", unexpected)
    normal = run_project(p)
    result = _result(normal, ident)
    assert result["radar"] == _result(normal, "Radar1")["radar"]
    assert result["result"]["radar_detected_frames"] == 2
    limited = deepcopy(p)
    next(n for n in limited["nodes"] if n["id"] == "Radar1")["params"]["range"] = .1
    restricted = _result(run_project(limited), ident)
    assert restricted["result"]["radar_detected_frames"] == 0
    assert restricted["result"]["lidar_detected_frames"] == result["result"]["lidar_detected_frames"]
    for key in ("ng_at_1", "ng_at_5", "ng_at_20", "top5_accuracy"):
        assert restricted["result"][key] == result["result"][key]


def test_isac_requires_same_trajectory_as_wired_radio_target():
    p, ident = _project("16-sigma-isac")
    p["settings"]["frames"] = 2
    ue = deepcopy(next(n for n in p["nodes"] if n["id"] == "UE1"))
    ue.update(id="UE2", name="UE2", x=2)
    p["nodes"].append(ue)
    p["edges"].append({"id": "RIS1-UE2-rf", "source": "RIS1", "target": "UE2",
                       "sourceHandle": "rf-out", "targetHandle": "rf-in"})
    # Both UEs are valid physical endpoints, but their time series must not
    # be mixed when the radio route is connected to the other endpoint.
    next(e for e in p["edges"] if e["target"] == ident and e["source"] == "UE1")["source"] = "UE2"
    with pytest.raises(ValidationError, match="share the connected UE trajectory"):
        run_project(p)

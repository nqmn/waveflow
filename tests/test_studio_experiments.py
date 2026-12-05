"""Scientific-study validation: factorial coverage, genuine RF parity and replay."""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math

import numpy as np
import pytest

pytest.importorskip("flask")
from app.studio import _json_safe, _project, run_project
from app.studio_experiments import run_experiment
from app.validators import ValidationError
from web_auth_helpers import test_app as create_app, signed_client


def node(ident, kind, x=0, **params):
    return {"id": ident, "name": ident, "type": kind, "x": x, "y": 1, "z": 1, "params": params}


def edge(a, b):
    return {"id": f"{a}-{b}", "source": a, "target": b, "sourceHandle": "rf-out", "targetHandle": "rf-in"}


def project():
    return {"action": "experiment-run", "nodes": [node("A", "ap", freqGHz=5.8, powerDbm=20, label="initial"),
                                                    node("U", "ue", 10)],
            "edges": [edge("A", "U")], "settings": {"seed": 99, "engine": "lightris"},
            "selection": {"ap": "A", "ue": "U"},
            "experiment_config": {"action": "graph-run", "seeds": [2, 7],
                                  "factors": [{"node_id": "A", "field": "params.powerDbm", "values": [10, 20]},
                                              {"node_id": "U", "field": "x", "values": [10, 20]}],
                                  "metrics": [{"name": "rx_power", "node_id": "U", "path": ["summary", "pwr_dBm"]},
                                              {"name": "snr", "node_id": "U", "path": ["outputs", "sensor-out", "value", "links", 0, "result", "snr_dB"]}]}}


def direct(p, **options):
    q = deepcopy(p)
    q["action"] = "direct"
    q["nodes"][1]["x"] = options["x"]
    q["nodes"][0]["params"]["powerDbm"] = options["power"]
    q["settings"]["seed"] = options["seed"]
    return run_project(q)["result"]


def _stub(metric_value, calls=None):
    def run(data):
        if calls is not None:
            calls.append(deepcopy(data))
        value = metric_value(data)
        return {"action": "graph-run", "result": {"graph_sha256": "a" * 64}, "graph": {"nodes": [
            {"id": "U", "summary": {"pwr_dBm": value}, "outputs": {"list": [value]}}]}, "warnings": ["test warning"]}
    return run


def _execute(p, callback):
    return run_experiment(p, *_project(p), callback, _json_safe)


def _one_metric(p):
    p["experiment_config"]["factors"] = []
    p["experiment_config"]["metrics"] = p["experiment_config"]["metrics"][:1]
    return p


def test_cartesian_native_rf_parity_and_replay_manifest():
    p = project()
    original = deepcopy(p)
    np.random.seed(4321)
    before = np.random.get_state()
    response = run_project(p)
    after = np.random.get_state()
    assert p == original
    assert before[0] == after[0] and before[2:] == after[2:]
    np.testing.assert_array_equal(before[1], after[1])
    assert response["action"] == "experiment-run"
    result = response["result"]
    assert (result["cases"], result["replicates"], result["runs"]) == (4, 2, 8)
    assert result["component_evaluations"] == 16 and result["route_evaluations"] == 8
    evidence = response["experiment"]
    rows = evidence["rows"]
    assert [(r["case_index"], r["seed"], r["factors"]) for r in rows] == [
        (i, seed, [power, x]) for i, (power, x) in enumerate([(10, 10), (10, 20), (20, 10), (20, 20)]) for seed in [2, 7]]
    for row in rows:
        native = direct(p, seed=row["seed"], power=row["factors"][0], x=row["factors"][1])
        assert row["metrics"]["rx_power"] == pytest.approx(native["pwr_dBm"])
        assert row["metrics"]["snr"] == pytest.approx(native["snr_dB"])
        assert len(row["graph_sha256"]) == 64
    assert rows[4]["metrics"]["rx_power"] - rows[0]["metrics"]["rx_power"] == pytest.approx(10)
    assert rows[0]["metrics"]["rx_power"] > rows[2]["metrics"]["rx_power"]
    assert len(evidence["summaries"]) == 4
    manifest = evidence["manifest"]
    expected_sha = hashlib.sha256(json.dumps(manifest, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()
    assert result["manifest_sha256"] == expected_sha
    replay = run_project({**manifest["project"], "action": "experiment-run", "experiment_config": manifest["config"]})
    assert replay == response
    changed = deepcopy(p)
    changed["experiment_config"]["seeds"] = [2, 8]
    assert run_project(changed)["result"]["manifest_sha256"] != expected_sha
    table = list(csv.DictReader(io.StringIO(evidence["csv"])))
    assert len(table) == result["runs"]
    assert float(table[0]["metric:snr"]) == rows[0]["metrics"]["snr"]
    assert table[0]["factor:A.params.powerDbm"] == "10"


def test_statistics_known_values_and_single_seed_uncertainty():
    p = _one_metric(project())
    p["experiment_config"]["seeds"] = [1, 3, 5]
    calls = []
    response = _execute(p, _stub(lambda d: d["settings"]["seed"], calls))
    summary = response["experiment"]["summaries"][0]["metrics"]["rx_power"]
    assert summary == {"n": 3, "mean": 3, "sample_sd": 2, "standard_error": pytest.approx(2/math.sqrt(3))}
    assert [c["settings"]["seed"] for c in calls] == [1, 3, 5]
    p["experiment_config"]["seeds"] = [4]
    summary = _execute(p, _stub(lambda d: 8))["experiment"]["summaries"][0]["metrics"]["rx_power"]
    assert summary == {"n": 1, "mean": 8, "sample_sd": None, "standard_error": None}


@pytest.mark.parametrize("modify, message", [
    (lambda p: p["experiment_config"].update(action="experiment-run"), "graph-run or temporal-run"),
    (lambda p: p["experiment_config"].update(seeds=[]), "requires"),
    (lambda p: p["experiment_config"].update(seeds=[1, 1]), "distinct"),
    (lambda p: p["experiment_config"].update(seeds=[True]), "integers"),
    (lambda p: p["experiment_config"].update(seeds=[-1]), "integers"),
    (lambda p: p["experiment_config"].update(seeds=[2**32]), "integers"),
    (lambda p: p["experiment_config"]["factors"][0].update(field="params.missing"), "existing scalar"),
    (lambda p: p["experiment_config"]["factors"][0].update(values=["10"]), "match the existing"),
    (lambda p: p["experiment_config"]["factors"][0].update(values=[float("inf")]), "finite"),
    (lambda p: p["experiment_config"]["factors"][0].update(values=[10, 10.0]), "distinct"),
    (lambda p: p["experiment_config"]["factors"][1].update(values=[10_001]), "coordinates"),
    (lambda p: p["experiment_config"]["factors"].append(deepcopy(p["experiment_config"]["factors"][0])), "unique"),
    (lambda p: p["experiment_config"]["metrics"][0].update(path=["id", "blah"]), "start with"),
    (lambda p: p["experiment_config"]["metrics"][0].update(path=["summary", True]), "tokens"),
    (lambda p: p["experiment_config"]["metrics"][1].update(name="rx_power"), "unique"),
    (lambda p: p["experiment_config"].update(seeds=list(range(9))), "32 total runs"),
    (lambda p: p["experiment_config"].update(action="temporal-run") or p.update(temporal_config={"steps": True}), "steps"),
])
def test_invalid_configuration_rejected_before_any_execution(modify, message):
    p = project()
    modify(p)
    calls = []
    with pytest.raises(ValidationError, match=message):
        _execute(p, _stub(lambda d: 1, calls))
    assert not calls


@pytest.mark.parametrize("value", [False, None, "12", [12], {"value": 12}, float("nan"), float("inf")])
def test_non_numeric_or_non_finite_metric_fails_not_dropped(value):
    p = _one_metric(project())
    with pytest.raises(ValidationError, match="case 0, seed 2.*finite numeric scalar"):
        _execute(p, _stub(lambda d: value))


def test_missing_metric_and_later_trial_failure_are_explicit():
    p = _one_metric(project())
    p["experiment_config"]["metrics"][0]["path"] = ["summary", "missing"]
    with pytest.raises(ValidationError, match="path does not exist"):
        _execute(p, _stub(lambda d: 1))
    p = _one_metric(project())
    before = deepcopy(p)
    with pytest.raises(ValidationError, match="case 0, seed 7"):
        _execute(p, _stub(lambda d: 1 if d["settings"]["seed"] == 2 else None))
    assert p == before


def test_aggregate_work_caps_preflight():
    p = _one_metric(project())
    p["experiment_config"]["seeds"] = list(range(32))
    p["nodes"].extend(node(f"X{i}", "human") for i in range(5))
    calls = []
    with pytest.raises(ValidationError, match="192 component evaluations"):
        _execute(p, _stub(lambda d: 1, calls))
    p = _one_metric(project())
    p["nodes"].append(node("GEN", "dataset-generator"))
    p["experiment_config"]["seeds"] = list(range(9))
    with pytest.raises(ValidationError, match="8 heavy evaluations"):
        _execute(p, _stub(lambda d: 1, calls))
    p = _one_metric(project())
    p["nodes"].extend([node("B", "ap"), node("C", "ap"), node("V", "ue"), node("W", "ue")])
    p["edges"] = [edge(a, b) for a in "ABC" for b in "UVW"]
    p["experiment_config"]["seeds"] = list(range(32))
    with pytest.raises(ValidationError, match="256 route evaluations"):
        _execute(p, _stub(lambda d: 1, calls))
    assert not calls


def test_experiment_evidence_cap_checks_cumulative_bytes(monkeypatch):
    import app.studio_experiments as engine
    monkeypatch.setattr(engine, "MAX_EVIDENCE_BYTES", 3_000)
    p = _one_metric(project())
    calls = []
    def large(d):
        stub = _stub(lambda d: 1, calls)(d)
        stub["graph"]["extra"] = "x" * 1800
        return stub
    with pytest.raises(ValidationError, match="case 0, seed 7.*Cumulative experiment run evidence"):
        _execute(p, large)
    assert len(calls) == 2


def test_csv_escapes_formula_like_text_and_preserves_raw_manifest():
    p = _one_metric(project())
    p["experiment_config"]["seeds"] = [2]
    p["experiment_config"]["factors"] = [{"node_id": "A", "field": "params.label", "values": ["=1+1", "normal"]}]
    evidence = _execute(p, _stub(lambda d: -12))["experiment"]
    assert evidence["rows"][0]["factors"] == ["=1+1"]
    table = list(csv.DictReader(io.StringIO(evidence["csv"])))
    assert table[0]["factor:A.params.label"] == "'=1+1"
    assert table[0]["metric:rx_power"] == "-12"
    assert table[1]["factor:A.params.label"] == "normal"


def test_experiment_authenticated_api_and_cli_parity():
    app = create_app()
    anonymous = app.test_client().post("/studio/api/run", json=project())
    assert anonymous.status_code == 401
    client = signed_client(app)
    p = _one_metric(project())
    p["experiment_config"]["seeds"] = [2]
    api = client.post("/studio/api/run", json=p)
    assert api.status_code == 200, api.get_json()
    cli = client.post("/studio/api/cli", json={**p, "command": "experiment-run"})
    assert cli.status_code == 200, cli.get_json()
    data = cli.get_json()
    assert "manifest_sha256" in data.pop("output")
    assert data == api.get_json()
    p["experiment_config"]["seeds"] = [-1]
    invalid = client.post("/studio/api/run", json=p)
    assert invalid.status_code == 400 and "integers" in invalid.get_json()["error"]


def test_temporal_experiment_reads_real_final_tick_and_warns_seed_overlap():
    p = _one_metric(project())
    p["experiment_config"].update(action="temporal-run", seeds=[2, 3])
    p["temporal_config"] = {"steps": 3, "dt_s": 0.5, "velocities_m_s": {"U": [2, 0, 0]}}
    original = deepcopy(p)
    response = run_project(p)
    assert p == original
    assert response["result"]["component_evaluations"] == 12
    assert response["experiment"]["manifest"]["metric_semantics"] == "final-tick"
    rows = response["experiment"]["rows"]
    for row in rows:
        native = direct(p, seed=row["seed"] + 2, power=20, x=12)
        initial = direct(p, seed=row["seed"], power=20, x=10)
        assert row["final_tick"] == 2
        assert row["metrics"]["rx_power"] == pytest.approx(native["pwr_dBm"])
        assert row["metrics"]["rx_power"] != pytest.approx(initial["pwr_dBm"])
        assert len(row["temporal_sha256"]) == 64
    assert any("sequences overlap" in warning for warning in response["warnings"])
    manifest = response["experiment"]["manifest"]
    replay = run_project({**manifest["project"], "action": "experiment-run", "experiment_config": manifest["config"]})
    assert replay == response


def test_replicate_seeds_drive_real_stochastic_sensor_and_fixed_seed_override():
    p = project()
    p["nodes"] = [node("L", "lidar", noiseStd=0.1, association="known-target", range=20), node("H", "human", 10)]
    p["edges"] = []
    p["experiment_config"] = {"action": "graph-run", "seeds": [5, 10, 15], "factors": [],
                              "metrics": [{"name": "centroid", "node_id": "L",
                                           "path": ["outputs", "sensor-out", "value", "features", "lidar_centroid_x_m"]}]}
    evidence = run_project(p)["experiment"]
    values = [r["metrics"]["centroid"] for r in evidence["rows"]]
    assert len(set(values)) == 3
    for value, seed in zip(values, [5, 10, 15]):
        raw = run_project({**p, "action": "graph-run", "settings": {**p["settings"], "seed": seed}})
        lidar = next(n for n in raw["graph"]["nodes"] if n["id"] == "L")
        assert value == lidar["outputs"]["sensor-out"]["value"]["features"]["lidar_centroid_x_m"]
    assert evidence["summaries"][0]["metrics"]["centroid"]["sample_sd"] == pytest.approx(np.std(values, ddof=1))
    p["nodes"][0]["params"]["seed"] = 17
    override = run_project(p)["experiment"]
    assert len({r["metrics"]["centroid"] for r in override["rows"]}) == 1
    assert override["summaries"][0]["metrics"]["centroid"]["sample_sd"] == 0

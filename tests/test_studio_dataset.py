"""Integration tests for the CLI-backed Studio Dataset Generator and ML source graph."""

from copy import deepcopy
import csv
import io
import math
import random
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

pytest.importorskip("flask")
pytest.importorskip("sklearn")
from web_auth_helpers import test_app as create_app, signed_client

from controller.beamsweeping.ml.tools import (
    dataset_builder,
    dataset_builder_static,
)


def node(name, kind, params=None):
    return {"id": name, "name": name, "type": kind, "params": params or {},
            "x": 0, "y": 0, "z": 0}


def edge(source, target, domain):
    return {"id": source + "-" + target, "source": source, "target": target,
            "sourceHandle": domain + "-out", "targetHandle": domain + "-in"}


def project(mode="ris-aware", samples=16, **overrides):
    return {
        "version": 1, "name": "Native generator integration",
        "nodes": [
            node("GEN", "dataset-generator", {"mode": mode, "samples": samples,
                                             "seed": 42, **overrides}),
            node("PREP", "features", {"method": "standardize"}),
            node("PRED", "ml-predictor", {"task": "regression", "algorithm": "ridge",
                 "features": "d_ap_ris,d_ris_ue,aoa_sin,aoa_cos", "targets": "best_angle",
                 "testFraction": .25, "seed": 42}),
            node("OUT", "prediction-output"),
        ],
        "edges": [edge("GEN", "PREP", "sensor"),
                  edge("PREP", "PRED", "ml"),
                  edge("PRED", "OUT", "control")],
    }


@pytest.fixture
def client():
    return signed_client(create_app())


def post(client, project, action):
    response = client.post("/studio/api/run", json={**project, "action": action})
    assert response.status_code == 200, response.json
    assert response.json["action"] == action
    return response.json


def generate(client, p):
    return post(client, p, "dataset-generate")["dataset"]


def row_dicts(d):
    return [dict(zip(d["columns"], values)) for values in d["rows"]]


def signed_deflection(row):
    # Compute from raw positions independently of the builder and its cached trig values.
    incident = math.atan2(row["ap_y"] - row["ris_y"], row["ap_x"] - row["ris_x"])
    outgoing = math.atan2(row["ue_y"] - row["ris_y"], row["ue_x"] - row["ris_x"])
    return (math.degrees(outgoing - incident) + 180) % 360 - 180


@pytest.mark.parametrize("mode", ["ris-aware", "stratified", "static", "simris"])
def test_native_generator_schema_and_label_physics(client, mode):
    p = project(mode=mode, samples=8, risElements=4)
    result = post(client, p, "dataset-generate")
    dataset = result["dataset"]
    assert dataset["schema"] == "waveflow-ml-v1"
    assert dataset["source_kind"] == "generated-rf"
    assert dataset["provenance"]["mode"] == mode
    assert len(dataset["rows"]) == result["result"]["row_count"] == 8
    assert result["result"]["column_count"] == len(dataset["columns"])
    assert 1 <= len(dataset["columns"]) <= 64
    assert len(set(dataset["columns"])) == len(dataset["columns"])
    expected = list(dataset_builder_static.FIELDNAMES if mode == "static" else dataset_builder.FIELDNAMES)
    if mode == "simris":
        expected += ["geo_angle", "oracle_gain_dB", "geo_gain_dB"]
    assert dataset["columns"] == expected
    for row in row_dicts(dataset):
        assert len(row) == len(expected)
        assert all(math.isfinite(v) for v in row.values())
        # Every mode uses real builder distances, not a synthetic mock or constant.
        ap = np.array([row["ap_" + axis] for axis in ("x", "y", "z")])
        ris = np.array([row["ris_" + axis] for axis in ("x", "y", "z")])
        ue = np.array([row["ue_" + axis] for axis in ("x", "y", "z")])
        assert row["d_ap_ris"] == pytest.approx(np.linalg.norm(ap - ris))
        assert row["d_ris_ue"] == pytest.approx(np.linalg.norm(ue - ris))
        signed = signed_deflection(row)
        assert abs(row["best_angle"]) <= 180
        if mode == "simris":
            assert row["geo_angle"] == pytest.approx(signed)
            assert row["oracle_gain_dB"] >= row["geo_gain_dB"] - 1e-8
        else:
            assert row["best_angle"] == pytest.approx(abs(signed) if mode == "static" else signed)
    assert len(set(tuple(row) for row in dataset["rows"])) == 8
    assert set(dataset["provenance"]["suggested_features"]).issubset(dataset["columns"])
    assert "best_angle" not in dataset["provenance"]["suggested_features"]


@pytest.mark.parametrize("mode", ["ris-aware", "stratified", "static", "simris"])
def test_seed_repeatability_and_isolation(client, mode):
    p = project(mode=mode, samples=4, risElements=4)
    state = random.getstate()
    np_state = np.random.get_state()
    first = generate(client, p)
    second = generate(client, p)
    assert first == second
    assert random.getstate() == state
    after = np.random.get_state()
    assert np_state[0] == after[0]
    np.testing.assert_array_equal(np_state[1], after[1])
    assert np_state[2:] == after[2:]
    p["nodes"][0]["params"]["seed"] += 1
    third = generate(client, p)
    assert first["rows"] != third["rows"]
    assert first["provenance"]["fingerprint"] != third["provenance"]["fingerprint"]


def test_static_positions_and_variable_receiver(client):
    p = project("static", samples=16, maxDeflection=60,
                apX=7, apY=8, apZ=1.2, risX=14, risY=8, risZ=.3,
                xMin=3, xMax=12, yMin=5, yMax=11, zMin=.4, zMax=2.5)
    dataset = generate(client, p)
    rows = row_dicts(dataset)
    assert len({(r["ue_x"], r["ue_y"], r["ue_z"]) for r in rows}) == 16
    for row in rows:
        assert [row["ap_" + a] for a in "xyz"] == [7, 8, 1.2]
        assert [row["ris_" + a] for a in "xyz"] == [14, 8, .3]
        assert 3 <= row["ue_x"] <= 12
        assert 5 <= row["ue_y"] <= 11
        assert .4 <= row["ue_z"] <= 2.5
        assert 0 <= row["best_angle"] <= 60


def test_cli_action_parity(client):
    p = project(samples=8)
    body = post(client, p, "dataset-generate")
    response = client.post("/studio/api/cli", json={**p, "command": "dataset-generate"})
    assert response.status_code == 200, response.json
    assert response.json["dataset"] == body["dataset"]
    assert "dataset-generate" in client.post("/studio/api/cli", json={"command": "help"}).json["output"]
    assert client.post("/studio/api/cli", json={**p, "command": "dataset-generate any-file.csv"}).status_code == 400



def test_ris_aware_studio_rows_match_native_cli_csv(client, tmp_path):
    # Run the actual CLI entry point (not the Studio /cli adapter) and
    # compare every field at full exported precision.
    target = tmp_path / "native.csv"
    script = Path(dataset_builder.__file__).resolve()
    subprocess.run([sys.executable, str(script), "--samples", "8", "--seed", "42",
                    "--ris-elements", "4", "--output", str(target)],
                   check=True, capture_output=True, timeout=30)
    with target.open(newline="") as stream:
        reader = csv.reader(stream)
        columns = next(reader)
        rows = [[float(value) for value in row] for row in reader]
    studio = generate(client, project(samples=8, risElements=4))
    assert studio["columns"] == columns
    np.testing.assert_allclose(studio["rows"], rows, rtol=1e-12, atol=1e-12)


def test_generated_table_trains_predicts_and_reloads_csv(client):
    p = project(samples=40, risElements=4)
    dataset = generate(client, p)
    p["dataset"] = dataset
    trained = post(client, p, "ml-train")
    assert trained["result"]["train_rows"] + trained["result"]["test_rows"] == 40
    assert trained["result"]["train_rows"] > 0 and trained["result"]["test_rows"] > 0
    assert trained["result"]["duplicate_feature_overlap"] == 0
    split = trained["artifacts"]["split"]
    assert set(split["train_indices"]).isdisjoint(split["test_indices"])
    model = trained["artifacts"]["model"]
    assert model["schema"] == "waveflow-predictor-v1"
    assert model["targets"] == ["best_angle"]
    # Frozen inference on newly generated independent rows (separate seed).
    p["predictor_model"] = model
    p["nodes"][0]["params"]["seed"] += 1
    fresh = generate(client, p)
    assert fresh["rows"] != dataset["rows"]
    p["dataset"] = fresh
    inferred = post(client, p, "ml-predict")
    assert inferred["result"]["predicted_rows"] == 40
    assert inferred["result"]["train_rows"] == 0
    assert inferred["artifacts"]["model"] == model

    # Re-import the exact numeric CSV content into a separate Data Input graph.
    buf = io.StringIO()
    csv.writer(buf).writerows([fresh["columns"], *fresh["rows"]])
    buf.seek(0)
    reader = csv.reader(buf)
    csv_data = {"schema": "waveflow-ml-v1", "columns": next(reader),
                "rows": [[float(value) for value in row] for row in reader]}
    assert csv_data["rows"] == fresh["rows"]
    imported = deepcopy(p)
    imported["nodes"][0] = node("GEN", "data-input")
    imported["dataset"] = csv_data
    imported_prediction = post(client, imported, "ml-predict")
    assert imported_prediction["rows"] == inferred["rows"]
    imported.pop("predictor_model")
    retrained = post(client, imported, "ml-train")
    assert retrained["result"]["train_rows"] + retrained["result"]["test_rows"] == 40


@pytest.mark.parametrize("params", [
    {"mode": "unknown"},
    {"samples": 0},
    {"samples": 1.5},
    {"samples": 5001},
    {"mode": "simris", "samples": 201},
    {"distanceMin": 8, "distanceMax": 3},
    {"mode": "stratified", "binsX": 1, "binsY": 1, "binsZ": 1, "samples": 10},
    {"frequencyGHz": -1},
    {"seed": -1},
])
def test_invalid_config_is_rejected(client, params):
    p = project()
    p["nodes"][0]["params"].update(params)
    r = client.post("/studio/api/run", json={**p, "action": "dataset-generate"})
    assert r.status_code == 400, r.json


@pytest.mark.parametrize("change", ["missing-generator", "two-generators"])
def test_generator_requires_unique_component(client, change):
    p = project()
    if change == "missing-generator":
        p["nodes"][0]["type"] = "data-input"
    else:
        p["nodes"].append(node("SECOND", "dataset-generator"))
    r = client.post("/studio/api/run", json={**p, "action": "dataset-generate"})
    assert r.status_code == 400, r.json


@pytest.mark.parametrize("change", ["ambiguous-source", "disconnected"])
def test_predictor_graph_rejects_bad_generator_wiring(client, change):
    p = project(samples=12, risElements=4)
    p["dataset"] = generate(client, p)
    if change == "ambiguous-source":
        p["nodes"].append(node("CSV", "data-input"))
    else:
        p["edges"] = [e for e in p["edges"] if e["source"] != "GEN"]
    r = client.post("/studio/api/run", json={**p, "action": "ml-train"})
    assert r.status_code == 400, r.json
    assert ("exactly one" if change == "ambiguous-source" else "disconnected") in r.json["error"]


def test_best_angle_not_silently_reinterpreted_as_global_azimuth(client):
    p = project(samples=12, risElements=4)
    p["dataset"] = generate(client, p)
    p["nodes"] += [
        node("CTL", "controller", {"policy": "predicted-azimuth",
                                   "target": "best_angle", "predictionRow": 0}),
        node("RIS", "ris"),
    ]
    p["edges"] += [edge("PRED", "CTL", "control"), edge("CTL", "RIS", "control")]
    r = client.post("/studio/api/run", json={**p, "action": "ml-train"})
    assert r.status_code == 400
    assert "deflection" in r.json["error"] and "azimuth" in r.json["error"]


@pytest.mark.parametrize("mode", ["ris-aware", "stratified", "static", "simris"])
def test_every_native_mode_can_train_with_suggested_features(client, mode):
    p = project(mode=mode, samples=16, risElements=4)
    dataset = generate(client, p)
    p["dataset"] = dataset
    p["nodes"][2]["params"]["features"] = ",".join(dataset["provenance"]["suggested_features"])
    trained = post(client, p, "ml-train")
    result = trained["result"]
    assert result["train_rows"] + result["test_rows"] == 16
    assert result["feature_count"] == len(dataset["provenance"]["suggested_features"])
    assert result["duplicate_feature_overlap"] == 0
    assert math.isfinite(result["mae"]) and math.isfinite(result["rmse"])
    p["predictor_model"] = trained["artifacts"]["model"]
    p["nodes"][0]["params"]["seed"] = 43
    p["dataset"] = generate(client, p)
    inferred = post(client, p, "ml-predict")
    assert inferred["result"]["predicted_rows"] == 16
    assert inferred["result"]["train_rows"] == 0
    assert inferred["artifacts"]["model"] == trained["artifacts"]["model"]


def test_model_fingerprint_survives_browser_json_number_normalization(client):
    p = project(samples=32, risElements=4)
    p["nodes"][2]["params"]["algorithm"] = "random-forest"
    p["dataset"] = generate(client, p)
    trained = post(client, p, "ml-train")

    # Browsers serialize integral JavaScript Numbers as integers, rather than
    # Python's float spelling. This does not change any learned coefficient.
    def browser_numbers(value):
        if isinstance(value, dict):
            return {k: browser_numbers(v) for k, v in value.items()}
        if isinstance(value, list):
            return [browser_numbers(v) for v in value]
        if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
            return int(value)
        return value

    p["predictor_model"] = browser_numbers(trained["artifacts"]["model"])
    inferred = post(client, p, "ml-predict")
    assert inferred["result"]["model_sha256"] == trained["result"]["model_sha256"]
    assert inferred["result"]["model_bytes"] == trained["result"]["model_bytes"]

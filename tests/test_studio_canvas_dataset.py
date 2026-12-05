"""HTTP integration coverage for physical canvas data and the ML workflow.

The native connect action is an independent replay path for numerical parity;
no synthetic Channel/Network monkeypatches are used in these tests.
"""
from copy import deepcopy
import csv
import io
import math
import random

import numpy as np
import pytest

pytest.importorskip("flask")
pytest.importorskip("sklearn")
from web_auth_helpers import test_app as create_app, signed_client


def node(name, kind, x=0, y=0, z=0, **params):
    return {"id": name.lower(), "name": name, "type": kind, "params": params,
            "x": x, "y": y, "z": z, "dx": 100, "dy": 100}


def edge(source, target, domain="rf"):
    return {"id": f"{source}-{target}-{domain}", "source": source, "target": target,
            "sourceHandle": f"{domain}-out", "targetHandle": f"{domain}-in"}


def project(samples=8, engine="lightris", multi=False, **params):
    p = {
        "version": 1, "name": "Canvas dataset integration",
        "nodes": [
            node("AP", "ap", 0, 2, 1, freqGHz=28, powerDbm=20, bandwidthMHz=20),
            node("RIS1", "ris", 5, 2, 1, arraySize=4, bits=2, freqGHz=28),
            node("UE", "ue", 8, 8, 1),
            node("GEN", "dataset-generator", mode="canvas", samples=samples,
                 seed=42, **params),
            node("PREP", "features", method="standardize"),
            node("PRED", "ml-predictor", task="regression", algorithm="ridge",
                 features="ue_x,ue_y,ue_z", targets="beam_azimuth_deg", testFraction=.25, seed=42),
            node("OUT", "prediction-output"),
        ],
        "edges": [edge("ap", "ris1"), edge("ris1", "ue"),
                  edge("gen", "prep", "sensor"), edge("prep", "pred", "ml"),
                  edge("pred", "out", "control")],
        "selection": {"ap": "ap", "ris": "ris1", "ue": "ue"},
        "settings": {"engine": engine, "environment": "indoor", "scenario": 1, "seed": 19},
    }
    if multi:
        # Similar panels near different sides of the sampled UE trajectory.
        p["nodes"].append(node("RIS2", "ris", 5, 14, 1, arraySize=4, bits=2, freqGHz=28))
        p["edges"] += [edge("ap", "ris2"), edge("ris2", "ue")]
    return p


def find(p, name):
    return next(n for n in p["nodes"] if n["id"] == name)


@pytest.fixture
def client():
    return signed_client(create_app())


def post(client, p, action):
    response = client.post("/studio/api/run", json={**p, "action": action})
    assert response.status_code == 200, response.json
    assert response.json["action"] == action
    return response.json


def generate(client, p):
    return post(client, p, "dataset-generate")["dataset"]


def rows(dataset):
    return [dict(zip(dataset["columns"], row)) for row in dataset["rows"]]


def reject(client, p):
    response = client.post("/studio/api/run", json={**p, "action": "dataset-generate"})
    assert response.status_code == 400, response.json
    assert response.json["error"]
    return response.json["error"]


def suggested(p, dataset):
    provenance = dataset["provenance"]
    config = find(p, "pred")["params"]
    config.update(features=",".join(provenance["suggested_features"]),
                  targets=provenance["target"], task=provenance["task"],
                  algorithm="decision-tree" if provenance["task"] == "classification" else "ridge")


def test_canvas_schema_and_schematic_independence(client):
    p = project(samples=7)
    body = post(client, p, "dataset-generate")
    dataset = body["dataset"]
    provenance = dataset["provenance"]
    assert dataset["schema"] == "waveflow-ml-v1"
    assert dataset["source_kind"] == "generated-rf"
    assert provenance["mode"] == "canvas"
    assert len(dataset["rows"]) == body["result"]["row_count"] == 7
    assert len(dataset["columns"]) == body["result"]["column_count"] <= 64
    assert len(set(dataset["columns"])) == len(dataset["columns"])
    assert provenance["target"] == "beam_azimuth_deg"
    assert provenance["task"] == "regression"
    assert set(provenance["suggested_features"]).issubset(dataset["columns"])
    assert provenance["target"] not in provenance["suggested_features"]
    assert all(math.isfinite(value) for row in dataset["rows"] for value in row if isinstance(value, (int, float)))
    assert all(len(row) == len(dataset["columns"]) for row in dataset["rows"])
    assert all([r["ap_x"], r["ap_y"], r["ap_z"]] == [0, 2, 1] for r in rows(dataset))
    changed = deepcopy(p)
    for i, n in enumerate(changed["nodes"]):
        n.update(dx=60*i, dy=-40*i)
    # Only the drawing moved, not any physical location or RF field.
    assert generate(client, changed) == dataset
    find(changed, "ris1")["x"] += 2
    new = generate(client, changed)
    assert new["rows"] != dataset["rows"]
    assert new["provenance"]["scene_fingerprint"] != provenance["scene_fingerprint"]
    assert new["provenance"]["fingerprint"] != provenance["fingerprint"]
    assert find(p, "ris1")["x"] == 5


def test_canvas_reproducibility_and_cli_api_parity(client):
    p = project(samples=8)
    pristine = deepcopy(p)
    # Studio must not leak changes to the process-global NumPy or Python RNG.
    state = random.getstate()
    np_state = np.random.get_state()
    first = generate(client, p)
    assert generate(client, p) == first
    result = client.post("/studio/api/cli", json={**p, "command": "dataset-generate"})
    assert result.status_code == 200, result.json
    assert result.json["dataset"] == first
    assert p == pristine
    assert state == random.getstate()
    after = np.random.get_state()
    assert np_state[0] == after[0]
    np.testing.assert_array_equal(np_state[1], after[1])
    assert np_state[2:] == after[2:]
    find(p, "gen")["params"]["seed"] += 1
    second = generate(client, p)
    assert first["rows"] != second["rows"]
    assert first["provenance"]["fingerprint"] != second["provenance"]["fingerprint"]


def replay(client, p, row, candidate):
    q = deepcopy(p)
    for wall in (n for n in q["nodes"] if n["type"] == "wall"):
        x, y = wall["x"], wall["y"]
        dx, dy = row.get("wall_dx", 0), row.get("wall_dy", 0)
        params = wall["params"]
        params.update(endX=params.get("endX", x + 2) + dx, endY=params.get("endY", y) + dy)
        wall.update(x=x + dx, y=y + dy)
    find(q, "ue").update(x=row["ue_x"], y=row["ue_y"], z=row["ue_z"])
    find(q, "ap")["params"].update(powerDbm=row["tx_power_dbm"], freqGHz=row["frequency_ghz"])
    for ris in (n for n in q["nodes"] if n["type"] == "ris"):
        ris["params"]["freqGHz"] = row["frequency_ghz"]
    q["settings"]["seed"] = row["channel_seed"]
    q["settings"].pop("beamAngle", None)
    q["selection"]["ris"] = candidate["id"]
    return post(client, q, "connect")["result"]


def assert_native_metrics(row, candidate, native):
    prefix = f"ris{candidate['index']+1}_"
    assert row[prefix + "snr_db"] == pytest.approx(native["snr_dB"], abs=1e-10)
    assert row[prefix + "power_dbm"] == pytest.approx(native["pwr_dBm"], abs=1e-10)
    assert row[prefix + "applied_azimuth_deg"] == pytest.approx(native["beam_angle"], abs=1e-10)
    assert row[prefix + "normal_deg"] == pytest.approx(native["ris_normal_angle_deg"], abs=1e-10)
    assert row[prefix + "engine"] == {"lightris": 0, "simris": 1}[native["channel_model_used"]]
    assert row[prefix + "fallback"] == int(native["channel_model_fallback_reason"] is not None)


@pytest.mark.parametrize("engine", ["lightris", "simris"])
def test_canvas_fixed_replays_native_connect_auto_azimuth(client, engine):
    p = project(samples=4, engine=engine, sampling="fixed")
    # A manual steering setting belongs to the Connect action, not the canvas
    # dataset labels: labels always use native auto-geometry.
    p["settings"]["beamAngle"] = -40
    dataset = generate(client, p)
    pv = dataset["provenance"]
    assert pv["candidates"] == [{"index": 0, "id": "ris1", "name": "RIS1"}]
    assert pv["engine_counts"].get(engine) == 4
    for i, row in enumerate(rows(dataset)):
        assert row["sample_index"] == i
        assert row["channel_seed"] == 42 + i
        assert [row["ue_x"], row["ue_y"], row["ue_z"]] == [8, 8, 1]
        assert row["tx_power_dbm"] == 20
        assert row["frequency_ghz"] == 28
        result = replay(client, p, row, pv["candidates"][0])
        assert_native_metrics(row, pv["candidates"][0], result)
        assert row["best_ris_index"] == 0
        assert row["best_snr_db"] == pytest.approx(result["snr_dB"])
        assert row["beam_azimuth_deg"] == pytest.approx(math.degrees(math.atan2(6, 3)))
    assert generate(client, p) == dataset


def test_canvas_parallel_winner_matches_each_native_candidate(client):
    p = project(samples=5, multi=True, panelMode="parallel", sampling="trajectory",
                offsetXMin=0, offsetXMax=0, offsetYMin=-5, offsetYMax=5)
    # Deliberately reverse node order and add an unwired RIS with much larger array.
    p["nodes"].append(node("RIS3", "ris", 8, 9, 1, arraySize=16, bits=2, freqGHz=28))
    p["nodes"].reverse()
    d = generate(client, p)
    pv = d["provenance"]
    assert pv["target"] == "best_ris_index"
    assert pv["task"] == "classification"
    assert pv["candidates"] == [{"index": 0, "id": "ris1", "name": "RIS1"},
                                {"index": 1, "id": "ris2", "name": "RIS2"}]
    assert len(d["columns"]) <= 64
    assert pv["engine_counts"].get("lightris") == 10
    for row in rows(d):
        native = [replay(client, p, row, candidate) for candidate in pv["candidates"]]
        for candidate, result in zip(pv["candidates"], native):
            assert_native_metrics(row, candidate, result)
        expected = max(range(len(native)), key=lambda i: native[i]["snr_dB"])
        assert row["best_ris_index"] == expected
        assert row["best_snr_db"] == pytest.approx(native[expected]["snr_dB"])
        assert row["beam_azimuth_deg"] == pytest.approx(native[expected]["beam_angle"])
    # Selected-only mode must not silently use the better, unselected RIS.
    find(p, "gen")["params"]["panelMode"] = "selected"
    p["selection"]["ris"] = "ris2"
    selected = generate(client, p)
    assert selected["provenance"]["candidates"] == [{"index": 0, "id": "ris2", "name": "RIS2"}]
    assert all(row["best_ris_index"] == 0 for row in rows(selected))
    assert [row["ris1_snr_db"] for row in rows(selected)] == pytest.approx([row["ris2_snr_db"] for row in rows(d)])


def test_canvas_random_bounds_and_grid_coverage(client):
    p = project(samples=9, sampling="random", offsetXMin=-1, offsetXMax=1,
                offsetYMin=-2, offsetYMax=2, offsetZMin=.1, offsetZMax=.4)
    random_samples = rows(generate(client, p))
    assert len({(r["ue_x"], r["ue_y"], r["ue_z"]) for r in random_samples}) == 9
    assert all(7 <= r["ue_x"] <= 9 and 6 <= r["ue_y"] <= 10 and 1.1 <= r["ue_z"] <= 1.4
               for r in random_samples)
    find(p, "gen")["params"].update(sampling="grid", offsetZMin=0, offsetZMax=0)
    grid = rows(generate(client, p))
    # A full 3x3 regular 2-D grid must be covered rather than independently
    # choosing random UEs or silently sampling only one diagonal.
    assert {(r["ue_x"], r["ue_y"], r["ue_z"]) for r in grid} == {
        (x, y, 1) for x in [7, 8, 9] for y in [6, 8, 10]}


def test_canvas_human_trajectory_and_rf_wall_sweeps(client):
    p = project(samples=5, targetSource="human", humanName="H2", sampling="trajectory",
                offsetXMin=-1, offsetXMax=1, offsetYMin=-2, offsetYMax=2,
                offsetZMin=0, offsetZMax=.4, powerMode="sweep", txPowerMin=12, txPowerMax=20,
                frequencyMode="sweep", frequencyMin=26, frequencyMax=30,
                wallMotion="translate", wallOffsetXMin=1, wallOffsetXMax=3,
                wallOffsetYMin=-1, wallOffsetYMax=1)
    p["nodes"] += [node("H1", "human", 1, 5, 1.5), node("H2", "human", 10, 9, 1.5),
                   node("W1", "wall", 3, 0, 0, endX=3, endY=10, attenuationDb=20)]
    before = deepcopy(p)
    d = generate(client, p)
    r = rows(d)
    for field, start, end in [("ue_x", 9, 11), ("ue_y", 7, 11), ("ue_z", 1.5, 1.9),
                              ("tx_power_dbm", 12, 20), ("frequency_ghz", 26, 30),
                              ("wall_dx", 1, 3), ("wall_dy", -1, 1)]:
        assert [row[field] for row in r] == pytest.approx(np.linspace(start, end, 5))
    scene = d["provenance"]["scene"]
    wall = find(scene, "w1")
    assert (wall["x"], wall["y"], wall["params"]["endX"], wall["params"]["endY"]) == (3, 0, 3, 10)
    assert find(scene, "ue")["x"] == 8
    assert find(scene, "h2")["x"] == 10
    assert p == before
    candidate = d["provenance"]["candidates"][0]
    assert all(row["beam_azimuth_deg"] == pytest.approx(math.degrees(math.atan2(row["ue_y"]-2, row["ue_x"]-5))) for row in r)
    # Native geometry targets the reported UE co-located at the human marker.
    for row in r:
        result = replay(client, p, row, candidate)
        assert row["beam_azimuth_deg"] == pytest.approx(result["beam_angle"])
        assert row["ris1_power_dbm"] == pytest.approx(result["pwr_dBm"])
        assert row["ris1_snr_db"] == pytest.approx(result["snr_dB"])


@pytest.mark.parametrize("engine", ["lightris", "simris"])
def test_canvas_wall_models_are_honest_and_reproducible(client, engine):
    p = project(samples=2, engine=engine, sampling="fixed", wallMotion="translate",
                wallOffsetXMin=0, wallOffsetXMax=5, wallOffsetYMin=0, wallOffsetYMax=0)
    p["nodes"].append(node("W1", "wall", 3, 0, 0, endX=3, endY=4, attenuationDb=20))
    # First translation crosses AP->RIS; second crosses neither hop.
    d = generate(client, p)
    candidate = d["provenance"]["candidates"][0]
    r = rows(d)
    assert [row["wall_dx"] for row in r] == [0, 5]
    expected_loss = [20, 0] if engine == "lightris" else [0, 0]
    assert [row["ris1_wall_loss_db"] for row in r] == expected_loss
    for row, loss in zip(r, expected_loss):
        native = replay(client, p, row, candidate)
        assert row["ris1_power_dbm"] == pytest.approx(native["pwr_dBm"])
        assert row["ris1_snr_db"] == pytest.approx(native["snr_dB"])
        assert native.get("wall_loss_dB", 0) == pytest.approx(loss)
        clear_scene = deepcopy(p)
        clear_scene["nodes"] = [n for n in clear_scene["nodes"] if n["type"] != "wall"]
        clear = replay(client, clear_scene, row, candidate)
        assert clear["pwr_dBm"] - native["pwr_dBm"] == pytest.approx(loss)
        assert clear["snr_dB"] - native["snr_dB"] == pytest.approx(loss)
    if engine == "simris":
        assert any("wall" in warning.lower() and "simris" in warning.lower()
                   for warning in d["provenance"]["warnings"])


@pytest.mark.parametrize("multi", [False, True])
def test_canvas_numeric_dataset_trains_and_predicts_from_exported_csv(client, multi):
    p = project(samples=32, multi=multi, panelMode="parallel" if multi else "selected",
                sampling="random", offsetYMin=-5, offsetYMax=8)
    dataset = generate(client, p)
    p["dataset"] = dataset
    suggested(p, dataset)
    pv = dataset["provenance"]
    # Suggested features MUST omit solved link data or per-row random seeds;
    # known/sensed position is allowed, but no target leakage.
    assert not {"sample_index", "channel_seed", "beam_azimuth_deg", "best_ris_index", "best_snr_db"}.intersection(pv["suggested_features"])
    assert not any(name.endswith(("_snr_db", "_power_dbm", "_applied_azimuth_deg", "_normal_deg", "_engine", "_fallback"))
                   for name in pv["suggested_features"] if name.startswith("ris"))
    if multi:
        assert {row["best_ris_index"] for row in rows(dataset)} == {0, 1}
    trained = post(client, p, "ml-train")
    assert trained["result"]["train_rows"] + trained["result"]["test_rows"] == 32
    assert trained["result"]["duplicate_feature_overlap"] == 0
    assert trained["result"]["targets"] == [pv["target"]]
    assert set(trained["artifacts"]["split"]["train_indices"]).isdisjoint(trained["artifacts"]["split"]["test_indices"])
    assert trained["artifacts"]["model"]["schema"] == "waveflow-predictor-v1"
    if not multi:
        assert math.isfinite(trained["result"]["rmse"])
    model = trained["artifacts"]["model"]
    p["predictor_model"] = model
    find(p, "gen")["params"]["seed"] += 1
    fresh = generate(client, p)
    assert fresh["rows"] != dataset["rows"]
    p["dataset"] = fresh
    inferred = post(client, p, "ml-predict")
    assert inferred["result"]["predicted_rows"] == 32
    assert inferred["result"]["train_rows"] == 0
    assert inferred["artifacts"]["model"] == model
    # Plain numeric CSV re-import has no provenance; class labels must survive
    # browser Number normalization as well as regression values.
    stream = io.StringIO()
    csv.writer(stream).writerows([fresh["columns"], *fresh["rows"]])
    stream.seek(0)
    reader = csv.reader(stream)
    def browser_numeric(value):
        number = float(value)
        return int(number) if number.is_integer() else number
    csv_data = {"schema": "waveflow-ml-v1", "columns": next(reader),
                "rows": [[browser_numeric(v) for v in row] for row in reader]}
    assert csv_data["rows"] == fresh["rows"]
    imported = deepcopy(p)
    find(imported, "gen")["type"] = "data-input"
    imported["dataset"] = csv_data
    imported_result = post(client, imported, "ml-predict")
    assert imported_result["rows"] == inferred["rows"]
    imported.pop("predictor_model")
    retrained = post(client, imported, "ml-train")
    assert retrained["result"]["train_rows"] + retrained["result"]["test_rows"] == 32


@pytest.mark.parametrize("change", ["disconnected", "wrong-handle", "reverse-wire", "serial-only", "selected-unwired", "ambiguous-ap", "ambiguous-ue", "missing-ris", "ambiguous-human"])
def test_canvas_rejects_missing_or_unsupported_rf_selection(client, change):
    p = project(samples=2)
    if change == "disconnected":
        p["edges"].remove(edge("ris1", "ue"))
    elif change == "wrong-handle":
        p["edges"][1]["sourceHandle"] = "control-out"
    elif change == "reverse-wire":
        p["edges"][1] = edge("ue", "ris1")
    elif change == "serial-only":
        p["nodes"].append(node("RIS2", "ris", 6, 3, 1))
        p["edges"][1:2] = [edge("ris1", "ris2"), edge("ris2", "ue")]
        find(p, "gen")["params"]["panelMode"] = "parallel"
    elif change == "selected-unwired":
        p["nodes"].append(node("RIS2", "ris", 6, 3, 1))
        p["selection"]["ris"] = "ris2"
    elif change == "ambiguous-ap":
        p["nodes"].append(node("AP2", "ap", -2, 2, 1))
        p["selection"].pop("ap")
    elif change == "ambiguous-ue":
        p["nodes"].append(node("UE2", "ue", 9, 3, 1))
        p["selection"].pop("ue")
    elif change == "missing-ris":
        p["selection"]["ris"] = "missing"
    elif change == "ambiguous-human":
        p["nodes"] += [node("H1", "human", 9, 4, 1), node("H2", "human", 9, 8, 1)]
        find(p, "gen")["params"]["targetSource"] = "human"
    reject(client, p)


@pytest.mark.parametrize("params", [
    {"samples": 0}, {"samples": 201}, {"samples": 2.5}, {"sampling": "unsupported"},
    {"panelMode": "serial"}, {"targetSource": "lidar"}, {"targetSource": "human"},
    {"offsetXMin": 4, "offsetXMax": 3}, {"seed": -1},
    {"powerMode": "sweep", "txPowerMin": 20, "txPowerMax": 10},
    {"frequencyMode": "sweep", "frequencyMin": 10, "frequencyMax": 1},
    {"wallMotion": "translate", "wallOffsetXMin": 2, "wallOffsetXMax": 1},
])
def test_canvas_config_validation(client, params):
    p = project(samples=2)
    find(p, "gen")["params"].update(params)
    reject(client, p)


def test_canvas_simris_sample_cap_and_unique_generator(client):
    p = project(samples=61, engine="simris")
    reject(client, p)
    find(p, "gen")["params"]["samples"] = 2
    p["nodes"].append(node("GEN2", "dataset-generator", mode="canvas"))
    reject(client, p)


def test_canvas_power_sweep_native_db_gain_and_seed_wrap(client):
    p = project(samples=3, sampling="fixed", powerMode="sweep", txPowerMin=16, txPowerMax=24)
    find(p, "gen")["params"]["seed"] = 2**32 - 1
    d = generate(client, p)
    r = rows(d)
    assert [row["channel_seed"] for row in r] == [2**32 - 1, 0, 1]
    # At a fixed geometry and frequency, an 8 dB increase in Tx power
    # produces exactly 8 dB more native received power and SNR.
    assert [row["tx_power_dbm"] for row in r] == [16, 20, 24]
    assert np.diff([row["ris1_power_dbm"] for row in r]) == pytest.approx([4, 4])
    assert np.diff([row["ris1_snr_db"] for row in r]) == pytest.approx([4, 4])


def test_canvas_tied_panels_stable_order_and_ml_guard(client):
    p = project(samples=8, multi=True, panelMode="parallel", sampling="fixed")
    find(p, "ris2").update(x=5, y=2, z=1)
    p["nodes"].reverse()
    d = generate(client, p)
    assert all(row["ris1_snr_db"] == pytest.approx(row["ris2_snr_db"]) and row["best_ris_index"] == 0
               for row in rows(d))
    assert any("one ris wins" in warning.lower() for warning in d["provenance"]["warnings"])
    p["dataset"] = d
    suggested(p, d)
    # Fixed identical features are valid synthetic dataset output but cannot
    # give an independent supervised training split.
    rejected = client.post("/studio/api/run", json={**p, "action": "ml-train"})
    assert rejected.status_code == 400, rejected.json
    assert rejected.json["error"]


def test_canvas_grid_incomplete_count_preserves_boundaries(client):
    p = project(samples=7, sampling="grid", offsetXMin=-1, offsetXMax=1,
                offsetYMin=-1, offsetYMax=1)
    r = rows(generate(client, p))
    grid = [(row["ue_x"], row["ue_y"]) for row in r]
    assert len(set(grid)) == 7
    assert grid[0] == (7, 7)
    assert grid[-1] == (9, 9)
    assert all(x in (7, 8, 9) and y in (7, 8, 9) for x, y in grid)


@pytest.mark.parametrize("change", ["frequency-mismatch", "coincident-azimuth", "translate-without-wall", "panel-cap", "evaluation-cap"])
def test_canvas_rejects_invalid_physics_and_work_budgets(client, change):
    p = project(samples=2, sampling="fixed")
    if change == "frequency-mismatch":
        find(p, "ris1")["params"]["freqGHz"] = 73
    elif change == "coincident-azimuth":
        find(p, "ue").update(x=5, y=2, z=2)
    elif change == "translate-without-wall":
        find(p, "gen")["params"]["wallMotion"] = "translate"
    elif change in ("panel-cap", "evaluation-cap"):
        for i in range(2, 6 if change == "panel-cap" else 5):
            ident = f"ris{i}"
            p["nodes"].append(node(ident.upper(), "ris", 5, 2+i, 1, arraySize=4, freqGHz=28))
            p["edges"] += [edge("ap", ident), edge(ident, "ue")]
        find(p, "gen")["params"]["panelMode"] = "parallel"
        if change == "evaluation-cap":
            find(p, "gen")["params"]["samples"] = 200
    reject(client, p)

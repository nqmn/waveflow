"""CSI temporal dataset, leak-safe forecasting and reference-policy integration.

Physics checks use the native deterministic SimRIS LOS tensors independently
of Studio's sequence adapter. No mock channels or accuracy thresholds.
"""
from copy import deepcopy
from itertools import product
import csv
import io
import json
import math
import random

import numpy as np
import pytest

pytest.importorskip("flask")
pytest.importorskip("sklearn")
from web_auth_helpers import test_app as create_app, signed_client
from risnet.channels.simris import evaluate_simris_los_reference


RUN = "/studio/api/run"
TEMPLATES = "/studio/api/templates"
CSI_TEMPLATES = (
    "18-csi-basic", "19-csi-mobility", "20-csi-multi-ris",
    "21-csi-lidar", "22-csi-predictive-beam",
)


def _node(ident, kind, xyz=(0, 0, 0), **params):
    return {"id": ident, "name": ident, "type": kind, "params": params,
            "x": xyz[0], "y": xyz[1], "z": xyz[2], "dx": 0, "dy": 0}


def _wire(a, b, out="rf-out", inp="rf-in"):
    return {"id": a + "-" + b, "source": a, "target": b,
            "sourceHandle": out, "targetHandle": inp}


def _project(multi=False, human=False, **params):
    generator = {"mode": "csi-time-series", "samples": 40,
                 "trajectoryCount": 3, "history": 3, "horizon": 2,
                 "dtMs": 2, "speedMps": 1, "headingDeg": 0,
                 "positionJitterM": .4, "headingJitterDeg": 15,
                 "seed": 42, "profile": "effective",
                 "panelMode": "parallel" if multi else "selected"}
    generator.update(params)
    if human:
        generator.update(targetSource="human", humanName="Human1", sensorMode="lidar")
    nodes = [
        _node("AP1", "ap", (0, 2, 1.5), freqGHz=28, powerDbm=20, bandwidthMHz=20),
        _node("RIS1", "ris", (5, 2, 1.5), freqGHz=28, arraySize=4, bits=2),
        _node("UE1", "ue", (8, 8, 1.5)),
        _node("GEN", "dataset-generator", **generator),
        _node("PREP", "features", method="standardize"),
        _node("ML", "ml-predictor", algorithm="ridge", task="regression",
              features="lag0_ris1_re,lag0_ris1_im",
              targets="future_ris1_re,future_ris1_im",
              splitMode="auto", groupColumn="", seed=42, testFraction=.25),
        _node("OUT", "prediction-output"),
    ]
    edges = [
        _wire("AP1", "RIS1"), _wire("RIS1", "UE1"),
        _wire("GEN", "PREP", "sensor-out", "sensor-in"),
        _wire("PREP", "ML", "ml-out", "ml-in"),
        _wire("ML", "OUT", "control-out", "control-in"),
    ]
    if multi:
        nodes.append(_node("RIS2", "ris", (5, 14, 1.5),
                           freqGHz=28, arraySize=4, bits=2))
        edges.extend([_wire("AP1", "RIS2"), _wire("RIS2", "UE1")])
    if human:
        nodes.extend([
            _node("Human1", "human", (8, 8, 0), height=1.7),
            _node("LiDAR1", "lidar", (2, 5, 2.5), rangeM=30,
                  noiseStdM=.02, maxRange=30, noiseStd=.02),
        ])
    return {
        "version": 1, "name": "CSI temporal integration",
        "nodes": nodes, "edges": edges,
        "settings": {"engine": "simris", "environment": "indoor", "scenario": 1,
                     "seed": 42, "frequencyGHz": 28},
        "selection": {"ap": "AP1", "ris": "RIS1", "ue": "UE1"},
    }


@pytest.fixture(scope="module")
def client():
    return signed_client(create_app())


def _post(client, p, action, status=200):
    resp = client.post(RUN, json={**p, "action": action})
    assert resp.status_code == status, resp.get_json()
    result = resp.get_json()
    if status == 200:
        assert result["action"] == action
    else:
        assert result.get("error")
    return result


def _generate(client, p):
    return _post(client, p, "dataset-generate")["dataset"]


def _config(p, ident):
    return next(n["params"] for n in p["nodes"] if n["id"] == ident)


def _rows(dataset):
    return [dict(zip(dataset["columns"], r)) for r in dataset["rows"]]


def _coefficient(row, prefix):
    return complex(row[prefix + "_re"], row[prefix + "_im"])


def _attach(p, dataset, split="auto"):
    p["dataset"] = dataset
    meta = dataset["provenance"]
    _config(p, "ML").update(
        features=",".join(meta["suggested_features"]),
        targets=",".join(meta["suggested_targets"]),
        splitMode=split,
    )


def _csv(dataset):
    buf = io.StringIO()
    csv.writer(buf).writerows([dataset["columns"], *dataset["rows"]])
    buf.seek(0)
    reader = csv.reader(buf)
    return {"schema": "waveflow-ml-v1", "columns": next(reader),
            "rows": [[float(v) for v in r] for r in reader]}


def _drop_columns(d, names):
    keep = [i for i, c in enumerate(d["columns"]) if c not in names]
    d["columns"] = [d["columns"][i] for i in keep]
    d["rows"] = [[r[i] for i in keep] for r in d["rows"]]


@pytest.mark.parametrize(("profile", "multi", "include_direct", "group_count"), [
    ("effective", False, True, 2),
    ("effective", True, False, 2),
    ("groups", False, True, 2),
    ("groups", False, False, 3),
])
def test_csi_schema_windows_and_chronological_truth(client, profile, multi,
                                                     include_direct, group_count):
    p = _project(multi=multi, profile=profile, includeDirect=include_direct,
                 groupCount=group_count, samples=20, trajectoryCount=2)
    d = _generate(client, p)
    meta = d["provenance"]
    assert d["schema"] == "waveflow-ml-v1"
    assert d["source_kind"] == "generated-csi" and meta["mode"] == "csi-time-series"
    assert meta["csi_scale"] == 1e6
    channels = (["ris1", "ris2"] if multi else ["ris1"]) if profile == "effective" else (
        ["g" + str(i + 1) for i in range(group_count)] + (["direct"] if include_direct else []))
    assert meta["channels"] == channels
    history, horizon = 3, 2
    assert meta["suggested_targets"] == [f"future_{c}_{part}" for c in channels for part in ("re", "im")]
    assert set(meta["suggested_features"]) == {
        f"lag{i}_{c}_{part}" for i in range(history) for c in channels for part in ("re", "im")
    }
    assert set(meta["suggested_features"]).isdisjoint(meta["suggested_targets"])
    assert len(d["columns"]) <= 64 and len(set(d["columns"])) == len(d["columns"])
    assert len(d["rows"]) == 2 * (20 - history + 1 - horizon)
    observed, labels = {}, {}
    for r in _rows(d):
        assert all(math.isfinite(v) for v in r.values())
        trajectory, anchor, target = r["trajectory_id"], r["anchor_step"], r["target_step"]
        assert history - 1 <= anchor < target < 20 and target == anchor + horizon
        assert r["time_s"] == pytest.approx(anchor * .002)
        assert r["target_time_s"] == pytest.approx(target * .002)
        for ch in channels:
            for lag in range(history):
                key = trajectory, anchor - lag, ch
                v = _coefficient(r, f"lag{lag}_{ch}")
                if key in observed:  # same sample occurs in overlapping histories
                    assert v == pytest.approx(observed[key], rel=1e-12, abs=1e-12)
                observed[key] = v
            key = trajectory, target, ch
            assert key not in labels
            labels[key] = _coefficient(r, f"future_{ch}")
    # Generation is noise-free in the CSI observations (LiDAR has separate noise).
    overlap = observed.keys() & labels.keys()
    assert len(overlap) > 0
    for key in overlap:
        assert observed[key] == pytest.approx(labels[key], abs=1e-12, rel=1e-12)


def test_los_amplitude_and_geometric_range_phase_match_native_simris(client):
    p = _project(samples=12, trajectoryCount=1, history=2, horizon=1,
                 channelModel="los", includeDirect=True, profile="groups",
                 groupCount=2, positionJitterM=0, headingJitterDeg=0)
    d = _generate(client, p)
    m = d["provenance"]
    groups = m["groups"]
    assert sorted(i for g in groups for i in g) == list(range(16))
    assert all(g == list(range(g[0], g[-1] + 1)) for g in groups)
    ap, ris, ue0 = [np.array([n[k] for k in "xyz"]) for n in p["nodes"][:3]]
    wavelength = 3e8 / 28e9
    step_duration = .002
    # Native LOS tensor gives amplitude and element phase. Studio's extra path
    # phase must evolve according to actual range, not re-draw random phases.
    def expected(step):
        ue = ue0 + np.array([step * step_duration, 0, 0])
        native = evaluate_simris_los_reference(
            ap, ris, ue, ris_side=4, frequency_GHz=28, environment="indoor",
            scenario=1, include_direct_path=True,
        )
        phase_reflected = np.exp(-2j * np.pi * (
            np.linalg.norm(ue - ris) - np.linalg.norm(ue0 - ris)) / wavelength)
        phase_direct = np.exp(-2j * np.pi * (
            np.linalg.norm(ue - ap) - np.linalg.norm(ue0 - ap)) / wavelength)
        cascaded = (native["G"][0, :] * native["H"][:, 0]) * phase_reflected
        return [cascaded[g].sum() * m["csi_scale"] for g in groups] + [
            native["D"][0, 0] * phase_direct * m["csi_scale"]]
    for r in _rows(d):
        for prefix, step in (("lag0", r["anchor_step"]), ("future", r["target_step"])):
            actual = [_coefficient(r, f"{prefix}_{ch}") for ch in m["channels"]]
            assert actual == pytest.approx(expected(step), rel=2e-10, abs=2e-10)
    assert abs(expected(1)[-1]) > 0
    assert np.angle(expected(1)[-1] / expected(0)[-1]) == pytest.approx(
        -2 * np.pi * (np.linalg.norm(ue0 + [.002, 0, 0] - ap)
                     - np.linalg.norm(ue0 - ap)) / wavelength,
        abs=1e-9)


@pytest.mark.parametrize("model", ["los", "rician"])
def test_stationary_channel_does_not_reset_per_frame(client, model):
    p = _project(channelModel=model, speedMps=0, trajectoryCount=2,
                 headingJitterDeg=0, positionJitterM=0, samples=20)
    d = _generate(client, p)
    values = {}
    for r in _rows(d):
        v = _coefficient(r, "lag0_ris1")
        key = r["trajectory_id"]
        if key in values:
            assert v == pytest.approx(values[key], abs=1e-12)
        values[key] = v
        assert v == pytest.approx(_coefficient(r, "future_ris1"), abs=1e-12)
    if model == "rician":
        assert abs(list(values.values())[0] - list(values.values())[1]) > 1e-8


def test_seed_repeatability_scene_coordinates_and_rng_isolation(client):
    p = _project(samples=20, trajectoryCount=2, channelModel="rician")
    py_state, np_state = random.getstate(), np.random.get_state()
    a = _generate(client, p)
    b = _generate(client, p)
    assert a == b
    assert random.getstate() == py_state
    np_after = np.random.get_state()
    assert np_state[0] == np_after[0] and np_state[2:] == np_after[2:]
    np.testing.assert_array_equal(np_state[1], np_after[1])
    # Canvas schematic coordinates are not physical movement.
    layout = deepcopy(p)
    layout["nodes"][1]["dx"] += 100
    layout["nodes"][1]["dy"] -= 200
    layout["edges"][0]["id"] = "new-visual-id"
    assert _generate(client, layout)["rows"] == a["rows"]
    layout["nodes"][1]["x"] += .5
    changed = _generate(client, layout)
    assert changed["rows"] != a["rows"]
    _config(p, "GEN")["seed"] = 43
    fresh = _generate(client, p)
    assert fresh["rows"] != a["rows"]
    assert fresh["provenance"]["fingerprint"] != a["provenance"]["fingerprint"]


def test_lidar_assisted_sequence_has_only_current_measured_features(client):
    d = _generate(client, _project(human=True, samples=20, trajectoryCount=2))
    meta = d["provenance"]
    assert {"lidar_x_m", "lidar_y_m"}.issubset(meta["suggested_features"])
    assert not any("truth" in c or c.startswith("future_") or c.startswith("ue_")
                   for c in meta["suggested_features"])
    assert all(-20 < r["lidar_x_m"] < 20 and -20 < r["lidar_y_m"] < 20 for r in _rows(d))
    assert len({(r["lidar_x_m"], r["lidar_y_m"]) for r in _rows(d)}) > 1


def _window_sets(rows, indices, history):
    return {(rows[i]["trajectory_id"], k)
            for i in indices
            for k in range(rows[i]["anchor_step"] - history + 1, rows[i]["target_step"] + 1)}


@pytest.mark.parametrize(("count", "split", "strategy"), [
    (3, "auto", "csi-trajectory-holdout"),
    (3, "group", "csi-trajectory-holdout"),
    (1, "auto", "csi-chronological-purged"),
    (1, "chronological", "csi-chronological-purged"),
    (3, "chronological", "csi-chronological-purged"),
])
def test_temporal_split_never_shares_raw_history_or_future(client, count, split, strategy):
    p = _project(trajectoryCount=count, samples=64)
    d = _generate(client, p)
    _attach(p, d, split=split)
    run = _post(client, p, "ml-train")
    metrics, artifact = run["result"], run["artifacts"]["split"]
    assert metrics["split_strategy"] == strategy
    tr, te, dropped = artifact["train_indices"], artifact["test_indices"], artifact["purged_indices"]
    assert tr and te
    assert not set(tr) & set(te) and not set(tr) & set(dropped) and not set(te) & set(dropped)
    assert metrics["train_rows"] + metrics["test_rows"] + metrics["purged_rows"] == len(d["rows"])
    assert artifact["purged_rows"] == len(dropped)
    assert artifact["window_overlap"] == 0
    rows = _rows(d)
    assert _window_sets(rows, tr, 3).isdisjoint(_window_sets(rows, te, 3))
    if strategy == "csi-trajectory-holdout":
        assert not dropped
        assert {rows[i]["trajectory_id"] for i in tr}.isdisjoint({rows[i]["trajectory_id"] for i in te})
    else:
        assert dropped
        for g in {rows[i]["trajectory_id"] for i in te}:
            assert max(rows[i]["target_step"] for i in tr if rows[i]["trajectory_id"] == g) < min(
                rows[i]["anchor_step"] - 2 for i in te if rows[i]["trajectory_id"] == g)
    assert artifact["history"] == 3 and artifact["horizon"] == 2
    assert artifact["dt_s"] == pytest.approx(.002)
    # Preprocessing and the portable ridge estimator must only use training rows.
    col = {c: i for i, c in enumerate(d["columns"])}
    x = np.array([[float(r[col[c]]) for c in d["provenance"]["suggested_features"]] for r in d["rows"]])
    y = np.array([[float(r[col[c]]) for c in d["provenance"]["suggested_targets"]] for r in d["rows"]])
    pre = run["artifacts"]["model"]["preprocessing"]
    assert pre["offset"] == pytest.approx(x[tr].mean(axis=0))
    std = np.std(x[tr], axis=0)
    std[std == 0] = 1
    assert pre["scale"] == pytest.approx(std)
    x = (x - np.array(pre["offset"])) / std
    xm, ym = x[tr].mean(axis=0), y[tr].mean(axis=0)
    xc = x[tr] - xm
    coef = np.linalg.solve(xc.T @ xc + np.eye(x.shape[1]), xc.T @ (y[tr] - ym))
    predictions = (x[te] - xm) @ coef + ym
    assert np.array([r["prediction"] for r in run["rows"]]) == pytest.approx(predictions)


def test_complex_forecast_metrics_and_persistence_match_independent_math(client):
    p = _project(multi=True, samples=30, trajectoryCount=3)
    d = _generate(client, p)
    _attach(p, d)
    report = _post(client, p, "ml-train")
    rows, target = _rows(d), d["provenance"]["channels"]
    actual, predicted, baseline = [], [], []
    for r in report["rows"]:
        source = rows[r["row_index"]]
        actual.append([_coefficient(source, "future_" + c) for c in target])
        predicted.append([complex(*r["prediction"][2*i:2*i+2]) for i in range(len(target))])
        baseline.append([_coefficient(source, "lag0_" + c) for c in target])
        assert r["actual"] == pytest.approx([x for v in actual[-1] for x in (v.real, v.imag)])
    actual, predicted, baseline = (np.asarray(a) for a in (actual, predicted, baseline))
    metrics = report["result"]
    for prefix, estimate in (("", predicted), ("persistence_", baseline)):
        error = np.abs(estimate - actual)**2
        nmse = np.sum(error) / np.sum(np.abs(actual)**2)
        rmse = np.sqrt(np.mean(error))
        assert metrics[prefix + "nmse"] == pytest.approx(nmse)
        assert metrics[prefix + "nmse_db"] == pytest.approx(10 * math.log10(nmse))
        assert metrics[prefix + "complex_rmse"] == pytest.approx(rmse)
        assert metrics[prefix + "complex_rmse_physical"] == pytest.approx(rmse / 1e6)


def test_csv_frozen_and_unlabelled_replay(client):
    p = _project(samples=30, trajectoryCount=3)
    d = _generate(client, p)
    _attach(p, d)
    trained = _post(client, p, "ml-train")
    model = json.loads(json.dumps(trained["artifacts"]["model"], allow_nan=False))
    q = deepcopy(p)
    _config(q, "GEN")["seed"] += 1
    q["dataset"] = _generate(client, q)
    q["predictor_model"] = model
    inferred = _post(client, q, "ml-predict")
    q["dataset"] = _csv(q["dataset"])
    next(n for n in q["nodes"] if n["id"] == "GEN")["type"] = "data-input"
    replay = _post(client, q, "ml-predict")
    assert replay["rows"] == inferred["rows"]
    assert replay["result"]["model_sha256"] == trained["result"]["model_sha256"]
    assert replay["result"]["train_rows"] == 0 and replay["result"]["scored_rows"] == len(q["dataset"]["rows"])
    # No label values required to forecast future coefficients.
    _drop_columns(q["dataset"], model["targets"])
    unlabelled = _post(client, q, "ml-predict")
    assert unlabelled["result"]["scored_rows"] == 0
    assert [r["prediction"] for r in unlabelled["rows"]] == [r["prediction"] for r in replay["rows"]]
    assert all(r["actual"] is None for r in unlabelled["rows"])


@pytest.mark.parametrize("bad", ["horizon", "dtMs"])
def test_frozen_forecast_rejects_incompatible_temporal_metadata(client, bad):
    p = _project(samples=24, trajectoryCount=3)
    _attach(p, _generate(client, p))
    trained = _post(client, p, "ml-train")
    p["predictor_model"] = trained["artifacts"]["model"]
    _config(p, "GEN")[bad] += 1
    p["dataset"] = _generate(client, p)
    _post(client, p, "ml-predict", status=400)


@pytest.mark.parametrize("mutation", [
    {"dtMs": 100, "speedMps": 5},  # displacement > lambda/2; Doppler alias
    {"speedMps": -1}, {"dtMs": 0}, {"history": 0}, {"horizon": 0},
    {"history": 3.5}, {"history": 9}, {"samples": 7},
    {"samples": 8, "history": 8, "horizon": 1},
    {"trajectoryCount": 0}, {"trajectoryCount": 13},
    {"groupCount": 4, "profile": "groups"},
    {"profile": "unknown"}, {"channelModel": "unknown"},
    {"sensorMode": "lidar", "targetSource": "ue"},
])
def test_csi_rejects_invalid_temporal_settings(client, mutation):
    _post(client, _project(**mutation), "dataset-generate", status=400)


@pytest.mark.parametrize("mutation", ["engine", "band", "disconnect", "group-multi"])
def test_csi_rejects_unsupported_rf_scene(client, mutation):
    p = _project(multi=(mutation == "group-multi"))
    if mutation == "engine":
        p["settings"]["engine"] = "lightris"
    elif mutation == "band":
        _config(p, "AP1")["freqGHz"] = _config(p, "RIS1")["freqGHz"] = 5.8
    elif mutation == "disconnect":
        p["edges"].pop(0)
    else:
        _config(p, "GEN")["profile"] = "groups"
    _post(client, p, "dataset-generate", status=400)


@pytest.mark.parametrize("mutation", [
    "future-feature", "trajectory-feature", "group-column", "fractional-id",
    "backwards-target", "time-grid", "lag-disagreement", "lag-pair",
    "duplicate-anchor", "single-trajectory-group",
])
def test_invalid_sequence_or_future_leakage_rejected(client, mutation):
    p = _project(samples=24, trajectoryCount=1 if mutation == "single-trajectory-group" else 3)
    d = _generate(client, p)
    _attach(p, d)
    ci = {c: i for i, c in enumerate(d["columns"])}
    cfg = _config(p, "ML")
    if mutation == "future-feature":
        # With a distinct target this would bypass the generic same-column guard.
        cfg["features"] += ",future_ris1_im"
        cfg["targets"] = "future_ris1_re"
    elif mutation == "trajectory-feature":
        cfg["features"] += ",trajectory_id"
    elif mutation == "group-column":
        cfg["groupColumn"] = "anchor_step"
    elif mutation == "fractional-id":
        d["rows"][0][ci["trajectory_id"]] = .125
    elif mutation == "backwards-target":
        d["rows"][0][ci["target_step"]] = d["rows"][0][ci["anchor_step"]] - 1
    elif mutation == "time-grid":
        d["rows"][0][ci["time_s"]] += .000123
    elif mutation == "lag-disagreement":
        d["rows"][1][ci["lag1_ris1_re"]] += 1000
    elif mutation == "lag-pair":
        _drop_columns(d, ["lag1_ris1_im"])
        cfg["features"] = ",".join(c for c in cfg["features"].split(",") if c != "lag1_ris1_im")
    elif mutation == "duplicate-anchor":
        d["rows"][1][ci["anchor_step"]] = d["rows"][0][ci["anchor_step"]]
    else:
        cfg["splitMode"] = "group"
    _post(client, p, "ml-train", status=400)


@pytest.mark.parametrize("slug", CSI_TEMPLATES)
def test_csi_reference_catalog_and_forecast_invariants(client, slug):
    listed = client.get(TEMPLATES).get_json()["templates"]
    assert slug in {t["id"] for t in listed}
    t = client.get(f"{TEMPLATES}/{slug}").get_json()["template"]
    assert t["action"] == "csi-forecast" and t["checks"]
    r = client.post(TEMPLATES + "/validate", json={"template_id": slug, "project": t["project"]})
    assert r.status_code == 200, r.get_json()
    validated = r.get_json()
    assert validated["passed"] and validated["status"] == "pass" and not validated["modified"], validated["checks"]
    run = validated["run"]
    assert run["action"] == "csi-forecast"
    result = run["result"]
    assert result["temporal_leakage_free"] and result["oracle_bounded"]
    assert result["test_rows"] > 0 and result["train_rows"] > 0
    assert result["nmse"] >= 0 and result["persistence_nmse"] >= 0
    for trace in run["trace"]:
        assert trace["target_step"] > trace["anchor_step"]
        assert trace["predicted_policy_snr_db"] <= trace["oracle_snr_db"] + 1e-8
        assert trace["persistence_policy_snr_db"] <= trace["oracle_snr_db"] + 1e-8
    assert result["mean_predicted_policy_rate_bps_hz"] <= result["mean_oracle_rate_bps_hz"] + 1e-8
    assert result["mean_persistence_policy_rate_bps_hz"] <= result["mean_oracle_rate_bps_hz"] + 1e-8
    if slug == "20-csi-multi-ris":
        assert 0 <= result["selection_accuracy"] <= 1


def test_raw_frames_rewindow_and_csv_preprocessing(client):
    p = _project(samples=20, trajectoryCount=2)
    generated = _post(client, p, "dataset-generate")
    raw = generated["raw_dataset"]
    assert raw["schema"] == "waveflow-ml-v1"
    assert raw["source_kind"] == "generated-csi-raw"
    assert raw["provenance"]["mode"] == "csi-time-series-raw"
    assert len(raw["rows"]) == 40
    assert raw["columns"] == ["trajectory_id", "step", "time_s", "csi_ris1_re", "csi_ris1_im"]
    assert generated["result"]["max_doppler_hz"] == pytest.approx(28e9 / 3e8)
    for trajectory in raw["provenance"]["trajectory_info"]:
        assert np.linalg.norm(trajectory["velocity_mps"]) == pytest.approx(1.)
    p["dataset"] = raw
    _config(p, "PREP").update(history=3, horizon=2)
    prepared = _post(client, p, "csi-window")
    assert prepared["raw_dataset"] == raw
    assert prepared["dataset"] == generated["dataset"]
    # A second history/horizon does not re-run RF; it addresses different
    # frames in the very same acquisition.
    _config(p, "PREP").update(history=4, horizon=3)
    rew = _post(client, p, "csi-window")["dataset"]
    assert len(rew["rows"]) == 2 * (20 - 4 - 3 + 1)
    assert rew["provenance"]["raw_fingerprint"] == prepared["dataset"]["provenance"]["raw_fingerprint"]
    assert rew["provenance"]["fingerprint"] != prepared["dataset"]["provenance"]["fingerprint"]
    raw_by_frame = {(r["trajectory_id"], r["step"]): r for r in _rows(raw)}
    for r in _rows(rew):
        for lag in range(4):
            original = raw_by_frame[r["trajectory_id"], r["anchor_step"] - lag]
            assert _coefficient(r, f"lag{lag}_ris1") == _coefficient(original, "csi_ris1")
        truth = raw_by_frame[r["trajectory_id"], r["target_step"]]
        assert _coefficient(r, "future_ris1") == _coefficient(truth, "csi_ris1")
    # CSV round trip loses provenance but not numeric time/channel samples.
    p["dataset"] = _csv(raw)
    next(n for n in p["nodes"] if n["id"] == "GEN")["type"] = "data-input"
    from_csv = _post(client, p, "csi-window")["dataset"]
    assert from_csv["source_kind"] == "prepared-csi"
    assert from_csv["columns"] == rew["columns"] and from_csv["rows"] == rew["rows"]
    _attach(p, from_csv)
    assert _post(client, p, "ml-train")["result"]["split_strategy"] == "csi-trajectory-holdout"


@pytest.mark.parametrize("malformed", [
    "gap", "duplicate", "time", "nan", "interleave", "origin", "complex-pair",
    "short-trajectory", "disconnect", "long-history",
])
def test_raw_preprocessing_rejects_bad_frame_sequences(client, malformed):
    p = _project(samples=12, trajectoryCount=2)
    raw = _post(client, p, "dataset-generate")["raw_dataset"]
    p["dataset"] = raw
    if malformed == "gap":
        del raw["rows"][3]
    elif malformed == "duplicate":
        raw["rows"].insert(3, raw["rows"][3].copy())
    elif malformed == "time":
        raw["rows"][3][raw["columns"].index("time_s")] += .0002
    elif malformed == "nan":
        raw["rows"][3][raw["columns"].index("csi_ris1_re")] = "nan"
    elif malformed == "interleave":
        raw["rows"].insert(3, raw["rows"].pop(12))
    elif malformed == "origin":
        raw["rows"][0][raw["columns"].index("time_s")] = .1
    elif malformed == "complex-pair":
        _drop_columns(raw, ["csi_ris1_im"])
    elif malformed == "short-trajectory":
        raw["rows"] = raw["rows"][:4] + raw["rows"][12:]
    elif malformed == "disconnect":
        p["edges"] = p["edges"][:2] + p["edges"][3:]
    else:
        _config(p, "PREP").update(history=17)
    _post(client, p, "csi-window", status=400)


def test_effective_channels_equal_group_sum_and_optional_direct(client):
    params = dict(channelModel="los", samples=10, trajectoryCount=1,
                  positionJitterM=0, headingJitterDeg=0)
    p = _project(profile="groups", groupCount=3, includeDirect=True, **params)
    # Four complex channels and three history frames -> 24 features.
    g = _generate(client, p)
    e = _generate(client, _project(includeDirect=True, **params))
    no_direct = _generate(client, _project(includeDirect=False, **params))
    for r_g, r_e, r_nd in zip(_rows(g), _rows(e), _rows(no_direct)):
        for prefix in ("lag0", "future"):
            group_sum = sum(_coefficient(r_g, f"{prefix}_{c}") for c in ("g1", "g2", "g3"))
            assert _coefficient(r_nd, f"{prefix}_ris1") == pytest.approx(group_sum, abs=1e-12)
            assert _coefficient(r_e, f"{prefix}_ris1") == pytest.approx(
                group_sum + _coefficient(r_g, f"{prefix}_direct"), abs=1e-12)


def test_lidar_scan_period_uses_only_latest_observation(client):
    p = _project(human=True, samples=40, trajectoryCount=2)
    _config(p, "LiDAR1")["scanRate"] = 20
    result = _post(client, p, "dataset-generate")
    raw = result["raw_dataset"]
    assert raw["provenance"]["lidar"]["scan_period_frames"] == 25
    scan_rows = {}
    for r in _rows(raw):
        block = r["trajectory_id"], r["step"] // 25
        position = r["lidar_x_m"], r["lidar_y_m"]
        assert position == scan_rows.setdefault(block, position)
    assert len(set(scan_rows.values())) == 4
    for r in _rows(result["dataset"]):
        assert (r["lidar_x_m"], r["lidar_y_m"]) == scan_rows[r["trajectory_id"], r["anchor_step"] // 25]


def test_group_phase_reference_matches_independent_exhaustive_oracle(client):
    template = client.get(TEMPLATES + "/22-csi-predictive-beam").get_json()["template"]
    graph = _post(client, template["project"], "graph-run")
    from app.studio_template_migration import reference_result
    run = reference_result(graph, "csi-forecast", template["result_node_id"])
    artifacts = run["artifacts"]
    dataset = artifacts["dataset"]
    m = dataset["provenance"]
    channels = m["channels"]
    groups = [c for c in channels if c != "direct"]
    levels = 2**m["phase_bits"]
    options = np.asarray(list(product(range(levels), repeat=len(groups))))
    phi = np.exp(2j * np.pi * options / levels)
    assert run["result"]["phase_codewords"] == len(options)
    rows = _rows(dataset)
    factor = 10**((m["tx_power_dbm"] + m["ap_gain_db"] + m["ue_gain_db"]
                    - m["noise_power_dbm"]) / 10) / m["csi_scale"]**2
    for forecast, decision, trace in zip(artifacts["predictions"],
                                         artifacts["policy"]["decisions"], run["trace"]):
        raw = rows[forecast["row_index"]]
        actual = np.array([_coefficient(raw, "future_" + c) for c in channels])
        stale = np.array([_coefficient(raw, "lag0_" + c) for c in channels])
        pred = np.asarray([complex(*forecast["prediction"][2*i:2*i+2])
                           for i in range(len(channels))])
        def power(x):
            direct = x[channels.index("direct")] if "direct" in channels else 0
            return np.abs(phi @ x[:len(groups)] + direct)**2
        truth = power(actual)
        for policy, state in (("predicted", pred), ("persistence", stale), ("oracle", actual)):
            selected = np.asarray(decision[policy + "_phase_indices"])
            assert len(selected) == len(groups) and np.all((0 <= selected) & (selected < levels))
            ix = np.flatnonzero(np.all(selected == options, axis=1))[0]
            assert power(state)[ix] == pytest.approx(np.max(power(state)), abs=1e-10)
            # SNR must score the chosen decision on actual future channel,
            # not on the predicted/stale CSI and not an unconstrained oracle.
            expected_snr_db = 10 * np.log10(max(factor * truth[ix], np.finfo(float).tiny))
            name = "oracle_snr_db" if policy == "oracle" else policy + "_policy_snr_db"
            assert trace[name] == pytest.approx(expected_snr_db, abs=1e-9)


@pytest.mark.parametrize("model", ["los", "rician"])
def test_csi_attenuates_two_reflected_hops_and_direct_path_separately(client, model):
    p = _project(samples=12, trajectoryCount=1, profile="groups", includeDirect=True,
                 channelModel=model, positionJitterM=0, headingJitterDeg=0)
    clear = _post(client, p, "dataset-generate")
    p["nodes"].extend([
        _node("Tx wall", "wall", (2, 1, 0), endX=2, endY=3, attenuationDb=8),
        _node("Rx wall", "wall", (7, 5.5, 0), endX=7, endY=6.5, attenuationDb=12),
        _node("Direct wall", "wall", (4, 4.5, 0), endX=4, endY=5.5, attenuationDb=6),
    ])
    blocked = _post(client, p, "dataset-generate")
    assert blocked["raw_dataset"]["columns"] == clear["raw_dataset"]["columns"]
    row_pairs = list(zip(_rows(clear["raw_dataset"]), _rows(blocked["raw_dataset"])))
    for open_row, blocked_row in row_pairs:
        for channel, db in [("g1", 20), ("g2", 20), ("direct", 6)]:
            before = _coefficient(open_row, "csi_" + channel)
            assert abs(before) > 0
            assert _coefficient(blocked_row, "csi_" + channel) == pytest.approx(
                before * 10 ** (-db / 20), rel=1e-11, abs=1e-13)
    assert blocked["result"]["wall_loss"]["direct"] == {"affected_frames": 12, "max_loss_db": 6}
    assert blocked["result"]["wall_loss"]["reflected"] == [
        {"panel": "RIS1", "affected_frames": 12, "max_loss_db": 20}]
    # Effective candidate CSI must combine already attenuated complex terms.
    _config(p, "GEN")["profile"] = "effective"
    effective = _post(client, p, "dataset-generate")["raw_dataset"]
    for e, (_, block) in zip(_rows(effective), row_pairs):
        expected = sum(_coefficient(block, "csi_" + ch) for ch in ("g1", "g2", "direct"))
        assert _coefficient(e, "csi_ris1") == pytest.approx(expected, rel=1e-11, abs=1e-13)


def test_csi_tracks_ue_entering_and_leaving_a_wall_shadow(client):
    p = _project(samples=40, trajectoryCount=1, profile="effective", includeDirect=False,
                 channelModel="los", headingDeg=90, positionJitterM=0, headingJitterDeg=0)
    clear = _post(client, p, "dataset-generate")
    p["nodes"].append(_node("Finite wall", "wall", (7, 6.0121, 0),
                            endX=7, endY=6.0379, attenuationDb=20))
    blocked = _post(client, p, "dataset-generate")
    affected = 0
    for a, b in zip(_rows(clear["raw_dataset"]), _rows(blocked["raw_dataset"])):
        # At x=7 the RIS→UE ray has progressed 2/3 of the distance in X.
        intersection_y = 6.0 + (2 / 3) * a["time_s"]
        shadow = 6.0121 < intersection_y < 6.0379
        affected += int(shadow)
        before = _coefficient(a, "csi_ris1")
        assert abs(before) > 0
        assert _coefficient(b, "csi_ris1") == pytest.approx(
            before * (.1 if shadow else 1.), rel=1e-11, abs=1e-13)
    assert 0 < affected < 40
    assert blocked["result"]["wall_loss"]["reflected"][0] == {
        "panel": "RIS1", "affected_frames": affected, "max_loss_db": 20
    }
    assert blocked["result"]["wall_loss"]["direct"]["affected_frames"] == 0
    assert blocked["result"]["raw_fingerprint"] != clear["result"]["raw_fingerprint"]

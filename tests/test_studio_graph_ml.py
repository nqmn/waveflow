"""Component-level checks for native dataset generation and reusable ML wiring."""
from copy import deepcopy
import math

import pytest
import numpy as np

pytest.importorskip("flask")
pytest.importorskip("sklearn")
from app.studio import run_project
from app.studio_graph_ml import HANDLERS
from app.validators import ValidationError


def node(ident, kind, xyz=(0., 0., 0.), **params):
    return {"id": ident, "name": ident, "type": kind, "params": params,
            "x": xyz[0], "y": xyz[1], "z": xyz[2]}


def edge(a, b, domain):
    return {"id": a+"-"+b, "source": a, "target": b,
            "sourceHandle": domain+"-out", "targetHandle": domain+"-in"}


def table(rows, columns=("x", "angle_deg")):
    return {"schema": "waveflow-ml-v1", "columns": list(columns), "rows": rows}


def ctx(nodes, edges=(), data=None, settings=None, selection=None):
    return {"data": data or {}, "nodes": nodes, "edges": list(edges),
            "settings": settings or {"engine": "lightris", "seed": 42},
            "selection": selection or {}, "run_project": run_project}


def invoke(n, ctx, **inputs):
    return HANDLERS[n["type"]](n, inputs, ctx)


def pipeline(source, prep, predictor, sink, context):
    raw, _ = invoke(source, context)
    prepared, prep_summary = HANDLERS["features"](prep, {"sensor-in": [raw["sensor-out"]]}, context)
    outputs, summary = HANDLERS["ml-predictor"](predictor, {"ml-in": [prepared["ml-out"]]}, context)
    ports, sink_summary = HANDLERS["prediction-output"](sink, {"control-in": [outputs["control-out"]]}, context)
    return raw["sensor-out"]["value"], prepared["ml-out"]["value"], outputs["control-out"]["value"], summary, sink_summary


def predictor(ident="pred", **params):
    base = dict(task="regression", algorithm="ridge", features="x", targets="angle_deg",
                testFraction=.25, seed=42)
    base.update(params)
    return node(ident, "ml-predictor", **base)


def test_train_and_frozen_inference_match_native_with_disjoint_data():
    src, prep, pred, sink = (node("data", "data-input"), node("prep", "features", method="standardize"),
                             predictor(), node("out", "prediction-output"))
    rows = [[float(i), 2.0*i+4.0] for i in range(80)]
    edges = [edge("data", "prep", "sensor"), edge("prep", "pred", "ml"), edge("pred", "out", "control")]
    c = ctx([src, prep, pred, sink], edges, {"dataset": table(rows)})
    dataset, features, trained, summary, sink_summary = pipeline(src, prep, pred, sink, c)
    native = run_project({"action": "ml-train", "dataset": dataset, "nodes": c["nodes"], "edges": edges})
    assert trained["rows"] == native["rows"]
    assert summary["execution"] == "held-out-training"
    assert summary["model_sha256"] == native["result"]["model_sha256"]
    split = trained["artifacts"]["split"]
    assert set(split["train_indices"]).isdisjoint(split["test_indices"])
    assert sink_summary["prediction_count"] == len(split["test_indices"])
    assert features["dataset"]["rows"] == rows  # no full-table scaling
    model = trained["artifacts"]["model"]
    # Run frozen inference on independent, unlabeled rows.
    c["data"] = {"dataset": table([[81.], [82.]], ("x",)), "predictor_model": model}
    inferred = pipeline(src, prep, pred, sink, c)[2]
    assert inferred["result"]["model_sha256"] == summary["model_sha256"]
    assert inferred["result"]["split_strategy"] == "frozen-inference"
    assert [r["row_index"] for r in inferred["rows"]] == [0, 1]
    assert all(r["actual"] is None for r in inferred["rows"])


def test_multiple_predictors_and_data_sources_are_isolated():
    src1, src2 = node("A", "data-input"), node("B", "data-input", datasetKey="second")
    prep, pa, pb, sink = node("prep", "features"), predictor("pa"), predictor("pb"), node("out", "prediction-output")
    data = {"datasets": {"A": table([[i, 2*i] for i in range(40)]),
                         "second": table([[i, 30+i] for i in range(40)])}}
    c = ctx([src1, src2, prep, pa, pb, sink], data=data)
    p1 = pipeline(src1, prep, pa, sink, c)[2]
    p2 = pipeline(src2, prep, pb, sink, c)[2]
    assert p1["result"]["model_sha256"] != p2["result"]["model_sha256"]
    c["data"].update(predictor_models={"pa": p1["artifacts"]["model"], "pb": p2["artifacts"]["model"]})
    c["data"]["datasets"] = {"A": table([[90.]], ("x",)), "second": table([[90.]], ("x",))}
    a, b = pipeline(src1, prep, pa, sink, c)[2], pipeline(src2, prep, pb, sink, c)[2]
    assert a["result"]["model_sha256"] == p1["result"]["model_sha256"]
    assert b["result"]["model_sha256"] == p2["result"]["model_sha256"]
    assert a["rows"] != b["rows"]


def test_native_dataset_generation_scoped_to_one_component():
    g1 = node("GEN1", "dataset-generator", mode="static", samples=24, seed=6)
    g2 = node("GEN2", "dataset-generator", mode="static", samples=24, seed=9)
    prep = node("prep", "features")
    pred = predictor(features="d_ris_ue", targets="best_angle")
    sink = node("out", "prediction-output")
    c = ctx([g1, g2, prep, pred, sink])
    raw, _, trained, summary, sink_summary = pipeline(g1, prep, pred, sink, c)
    independent = run_project({"action": "dataset-generate", "nodes": [g1], "settings": c["settings"]})
    assert raw == independent["dataset"]
    assert sink_summary["prediction_count"] == summary["test_rows"]
    assert trained["artifacts"]["model"]["schema"] == "waveflow-predictor-v1"
    raw2, _ = invoke(g2, c)
    assert raw2["sensor-out"]["value"]["provenance"]["fingerprint"] != raw["provenance"]["fingerprint"]


def test_raw_csi_preprocessing_and_native_chronological_holdout():
    ap = node("AP", "ap", (1, 2, 1.5), freqGHz=28, powerDbm=20)
    ris = node("RIS", "ris", (5, 2, 1.5), freqGHz=28, arraySize=4, bits=2)
    ue = node("UE", "ue", (8, 8, 1.5))
    gen = node("gen", "dataset-generator", mode="csi-time-series", output="raw", samples=50,
               trajectoryCount=1, history=2, horizon=2, dtMs=2, speedMps=.15, seed=42,
               channelModel="los")
    prep = node("prep", "features", method="standardize", history=2, horizon=2)
    pred = predictor(features="lag0_ris1_re,lag0_ris1_im,lag1_ris1_re,lag1_ris1_im",
                     targets="future_ris1_re,future_ris1_im", splitMode="chronological",
                     groupColumn="trajectory_id")
    sink = node("out", "prediction-output")
    c = ctx([ap, ris, ue, gen, prep, pred, sink], [edge("AP", "RIS", "rf"), edge("RIS", "UE", "rf")],
            settings={"engine": "simris", "environment": "indoor", "seed": 42, "scenario": 1},
            selection={"ap": "AP", "ris": "RIS", "ue": "UE"})
    raw, features, trained, summary, _ = pipeline(gen, prep, pred, sink, c)
    assert raw["source_kind"] == "generated-csi-raw"
    assert len(features["dataset"]["rows"]) == 47
    assert summary["split_strategy"] == "csi-chronological-purged"
    split = trained["artifacts"]["split"]
    assert split["purged_indices"]
    assert set(split["train_indices"]).isdisjoint(split["test_indices"])
    assert trained["artifacts"]["model"]["csi_sequence"]["history"] == 2


def observation(sensor, feature, value):
    return {"kind": "observations", "value": {"sensor_type": sensor, "features": {feature: value},
                                               "provenance": {"mode": "synthetic"}, "raw": {}}}


def test_named_observation_fusion_does_not_supply_targets():
    prep = node("prep", "features", method="none")
    p = ctx([prep])
    lidar = observation("lidar", "range_m", 10.0)
    radar = observation("radar", "range_m", 11.0)
    output, summary = HANDLERS["features"](prep, {"sensor-in": [lidar, radar]}, p)
    assert output["ml-out"]["value"]["dataset"]["columns"] == ["lidar_range_m", "radar_range_m"]
    assert output["ml-out"]["value"]["dataset"]["rows"] == [[10.0, 11.0]]
    assert summary["observation_count"] == 2
    lidar2 = deepcopy(lidar)
    lidar2["value"].update(feature_prefix="left_lidar", features={"left_lidar_range_m": 15.})
    fused, _ = HANDLERS["features"](prep, {"sensor-in": [lidar, lidar2]}, p)
    assert fused["ml-out"]["value"]["dataset"]["columns"] == ["lidar_range_m", "left_lidar_range_m"]
    with pytest.raises(ValidationError, match="Duplicate sensor feature"):
        HANDLERS["features"](prep, {"sensor-in": [lidar, lidar]}, p)
    with pytest.raises(ValidationError, match="exactly one"):
        HANDLERS["features"](prep, {"sensor-in": [lidar, {"kind": "dataset", "value": table([[1., 2.]])}]}, p)


def test_sensor_frozen_prediction_through_preprocessing():
    src = node("data", "data-input")
    prep = node("prep", "features", method="none")
    pred, sink = predictor(features="lidar_range_m,radar_range_m"), node("out", "prediction-output")
    c = ctx([src, prep, pred, sink], data={
        "dataset": table([[i, i+1, 2*i] for i in range(20)], ("lidar_range_m", "radar_range_m", "angle_deg"))
    })
    trained = pipeline(src, prep, pred, sink, c)[2]
    c["data"]["predictor_model"] = trained["artifacts"]["model"]
    output, _ = HANDLERS["features"](prep, {"sensor-in": [
        observation("lidar", "lidar_range_m", 25.0), observation("radar", "radar_range_m", 26.)
    ]}, c)
    out, summary = HANDLERS["ml-predictor"](pred, {"ml-in": [output["ml-out"]]}, c)
    assert summary["split_strategy"] == "frozen-inference"
    assert out["control-out"]["value"]["rows"][0]["actual"] is None
    assert out["control-out"]["value"]["rows"][0]["prediction"] == pytest.approx(50, abs=.5)


def test_controller_guards_and_position_geometry():
    ctl = node("ctl", "controller", policy="predicted-azimuth", target="angle_deg", predictionRow=5)
    c = ctx([ctl])
    value = {"result": {"targets": ["angle_deg"], "task": "regression"},
             "rows": [{"row_index": 5, "prediction": 210.}], "action": "ml-predict"}
    inp = {"control-in": [{"kind": "prediction", "value": value}]}
    out, summary = HANDLERS["controller"](ctl, inp, c)
    assert summary["azimuth_deg"] == -150.0
    assert out["control-out"]["kind"] == "beam-command"
    value["result"]["task"] = "classification"
    with pytest.raises(ValidationError, match="regression"):
        HANDLERS["controller"](ctl, inp, c)
    value["result"]["task"] = "regression"
    value["rows"] = []
    with pytest.raises(ValidationError, match="does not exist"):
        HANDLERS["controller"](ctl, inp, c)
    ctl["params"].update(policy="position-azimuth")
    ris = node("ris", "ris", (2., 3., 0.))
    c = ctx([ctl, ris], [edge("ctl", "ris", "control")])
    inp = {"control-in": [{"kind": "position-estimate", "value": {"detected": True, "x_m": 6., "y_m": 6.}}]}
    _, summary = HANDLERS["controller"](ctl, inp, c)
    assert summary["azimuth_deg"] == pytest.approx(math.degrees(math.atan2(3, 4)))
    assert summary["ris_id"] == "ris"
    inp["control-in"][0]["value"]["detected"] = False
    with pytest.raises(ValidationError, match="No position estimate"):
        HANDLERS["controller"](ctl, inp, c)


def test_reject_invalid_models_and_non_associated_geometric_sensor():
    ml = node("m", "ml", model="Location-aware GNN + no-location ablation")
    prep = node("prep", "features")
    c = ctx([ml, prep])
    obs = {"kind": "observations", "value": {"sensor_type": "lidar",
           "features": {"lidar_centroid_x_m": 3., "lidar_centroid_y_m": 5.},
           "raw": {}, "provenance": {"mode": "synthetic", "association": "unassociated"}}}
    prepared, _ = HANDLERS["features"](prep, {"sensor-in": [obs]}, c)
    inputs = {"ml-in": [prepared["ml-out"]]}
    with pytest.raises(ValidationError, match="specific to its reference"):
        HANDLERS["ml"](ml, inputs, c)
    ml["params"]["model"] = "Geometric LiDAR prior"
    with pytest.raises(ValidationError, match="known-target"):
        HANDLERS["ml"](ml, inputs, c)
    obs["value"]["provenance"]["association"] = "known-target"
    out, _ = HANDLERS["ml"](ml, inputs, c)
    assert out["control-out"]["value"]["x_m"] == 3.
    obs["value"].update(feature_prefix="left_lidar", features={"left_lidar_centroid_x_m": 3., "left_lidar_centroid_y_m": 5.})
    custom, _ = HANDLERS["ml"](ml, inputs, c)
    assert custom["control-out"]["value"]["x_m"] == 3.


def test_legacy_synthetic_learned_detector_uses_existing_estimator():
    from app.studio_sensing import _scene, _rng
    sensor, human = np.array([1., 2., 1.]), np.array([4., 5., 0.])
    cloud, _ = _scene(sensor, human, 0., 1.7, 20., .025, _rng(42, 777))
    obs = {"kind": "observations", "value": {"sensor_type": "lidar", "features": {"point_count": len(cloud)},
           "raw": {"points_xyz_m": cloud.tolist(), "sensor_xyz_m": sensor.tolist(), "ground_z_m": 0.,
                   "max_range_m": 20., "noise_std_m": .025, "seed": 42},
           "provenance": {"mode": "synthetic", "association": "unassociated"}}}
    ml, prep = node("m", "ml", model="synthetic-lidar-detector"), node("p", "features", method="cluster shape")
    c = ctx([ml, prep])
    prepared, _ = HANDLERS["features"](prep, {"sensor-in": [obs]}, c)
    _, summary = HANDLERS["ml"](ml, {"ml-in": [prepared["ml-out"]]}, c)
    assert summary["detected"]
    assert summary["training_scenes"] > 0 and summary["calibration_scenes"] > 0
    assert math.hypot(summary["x_m"]-4., summary["y_m"]-5.) < .5


def test_predict_mode_requires_frozen_artifact_and_dataset_validation():
    src, prep, pred, sink = node("data", "data-input"), node("p", "features"), predictor(mode="predict"), node("out", "prediction-output")
    c = ctx([src, prep, pred, sink], data={"dataset": table([[1., 2.]])})
    with pytest.raises(ValidationError, match="attached frozen model"):
        pipeline(src, prep, pred, sink, c)
    c["data"]["dataset"]["rows"] = [[float("nan"), 5.]]
    with pytest.raises(ValidationError, match="finite"):
        invoke(src, c)


def test_csi_generator_selects_explicit_lidar_in_multi_sensor_canvas():
    from app.studio_templates import get_legacy_template
    p = deepcopy(get_legacy_template("21-csi-lidar")["project"])
    original_lidar = next(n for n in p["nodes"] if n["type"] == "lidar")
    additional_lidar = {**deepcopy(original_lidar), "id": "Lidar2", "name": "Lidar2"}
    gen = next(n for n in p["nodes"] if n["type"] == "dataset-generator")
    gen["params"].update(lidarId=original_lidar["id"], samples=16, trajectoryCount=2)
    c = ctx(p["nodes"] + [additional_lidar], p["edges"], settings=p["settings"], selection=p["selection"])
    outputs, _ = invoke(gen, c)
    first = outputs["sensor-out"]["value"]
    c["nodes"].remove(additional_lidar)
    outputs, _ = invoke(gen, c)
    assert first == outputs["sensor-out"]["value"]
    gen["params"]["lidarId"] = "nonexistent"
    with pytest.raises(ValidationError, match="identify one LiDAR"):
        invoke(gen, c)

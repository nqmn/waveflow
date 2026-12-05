"""Standalone train/frozen predict graph: split isolation, math and safe artifacts."""
from copy import deepcopy
import json

import numpy as np
import pytest

pytest.importorskip("sklearn")
from app.studio_predictor import run_predictor
from app.validators import ValidationError


def _project(algorithm="decision-tree", task="classification", method="standardize", grouped=True):
    targets = "beam" if task == "classification" else "azimuth,power"
    nodes = [
        {"id": "Input", "type": "data-input", "params": {}},
        {"id": "Prep", "type": "features", "params": {"method": method}},
        {"id": "ML", "type": "ml-predictor", "params": {
            "algorithm": algorithm, "task": task, "features": "range,angle",
            "targets": targets, "groupColumn": "capture" if grouped else "",
            "seed": 17, "testFraction": .25}},
        {"id": "Out", "type": "prediction-output", "params": {}},
    ]
    edges = [
        {"source": "Input", "target": "Prep", "sourceHandle": "sensor-out", "targetHandle": "sensor-in"},
        {"source": "Prep", "target": "ML", "sourceHandle": "ml-out", "targetHandle": "ml-in"},
        {"source": "ML", "target": "Out", "sourceHandle": "control-out", "targetHandle": "control-in"},
    ]
    rng = np.random.default_rng(17)
    rows = []
    for i in range(160):
        group = f"capture{i // 8}"
        distance = float(rng.uniform(2, 30))
        angle = float(rng.uniform(-60, 60))
        rows.append([str(distance), angle, "left" if angle < -20 else "right" if angle > 20 else "middle",
                     1.2 * angle + .1 * distance, 2 * distance - .2 * angle, group])
    return {"action": "ml-train", "nodes": nodes, "edges": edges,
            "dataset": {"schema": "waveflow-ml-v1",
                        "columns": ["range", "angle", "beam", "azimuth", "power", "capture"],
                        "rows": rows}}


@pytest.mark.parametrize(("algorithm", "task"), [
    ("decision-tree", "classification"), ("decision-tree", "regression"),
    ("random-forest", "classification"), ("random-forest", "regression"),
    ("knn", "classification"), ("knn", "regression"),
    ("logistic", "classification"), ("ridge", "regression"),
    ("mlp", "classification"), ("mlp", "regression"),
])
def test_all_supported_models_train_and_replay(algorithm, task):
    data = _project(algorithm, task)
    trained = run_predictor(data)
    result = trained["result"]
    model = trained["artifacts"]["model"]
    split = trained["artifacts"]["split"]
    assert result["training_performed"] is True
    assert result["model_bytes"] > 0
    assert result["inference_ms"] >= 0 and result["training_ms"] >= 0
    assert result["scored_rows"] == result["test_rows"] == len(trained["rows"])
    assert result["train_rows"] + result["test_rows"] == len(data["dataset"]["rows"])
    assert not set(split["train_indices"]) & set(split["test_indices"])
    assert not set(split["train_groups"]) & set(split["test_groups"])
    assert result["group_overlap"] == result["duplicate_feature_overlap"] == 0
    if task == "classification":
        assert 0 <= result["f1_macro"] <= 1
        assert result["accuracy"] == pytest.approx(np.mean([r["actual"] == r["prediction"] for r in trained["rows"]]))
    else:
        error = np.array([np.array(r["actual"]) - r["prediction"] for r in trained["rows"]])
        assert result["mae"] == pytest.approx(np.mean(np.abs(error)))
        assert result["rmse"] == pytest.approx(np.sqrt(np.mean(error**2)))
    # Reuse the frozen JSON only (including preprocessing), with reordered columns.
    restored = json.loads(json.dumps(model, allow_nan=False))
    prediction = deepcopy(data)
    prediction["action"] = "ml-predict"
    prediction["predictor_model"] = restored
    prediction["dataset"]["columns"] = data["dataset"]["columns"][::-1]
    prediction["dataset"]["rows"] = [data["dataset"]["rows"][i][::-1] for i in split["test_indices"]]
    replay = run_predictor(prediction)
    assert replay["result"]["training_performed"] is False
    assert replay["result"]["train_rows"] == 0
    assert replay["result"]["model_sha256"] == result["model_sha256"]
    assert [r["prediction"] for r in replay["rows"]] == [r["prediction"] for r in trained["rows"]]
    assert [r["actual"] for r in replay["rows"]] == [r["actual"] for r in trained["rows"]]
    repeat = run_predictor(data)
    assert repeat["artifacts"] == trained["artifacts"]
    assert repeat["rows"] == trained["rows"]


@pytest.mark.parametrize("method", ["none", "standardize", "minmax"])
def test_preprocessing_statistics_only_fit_on_train(method):
    data = _project("ridge", "regression", method)
    run = run_predictor(data)
    train = run["artifacts"]["split"]["train_indices"]
    x = np.array([[float(v) for v in data["dataset"]["rows"][i][:2]] for i in train])
    p = run["artifacts"]["model"]["preprocessing"]
    offset, scale = {"none": (np.zeros(2), np.ones(2)),
                     "standardize": (x.mean(axis=0), x.std(axis=0)),
                     "minmax": (x.min(axis=0), np.ptp(x, axis=0))}[method]
    assert p["offset"] == pytest.approx(offset)
    assert p["scale"] == pytest.approx(scale)


def test_ridge_independent_closed_form_and_multioutput():
    data = _project("ridge", "regression", "none")
    run = run_predictor(data)
    tr = run["artifacts"]["split"]["train_indices"]
    te = run["artifacts"]["split"]["test_indices"]
    x = np.array([[float(v) for v in r[:2]] for r in data["dataset"]["rows"]])
    y = np.array([r[3:5] for r in data["dataset"]["rows"]])
    xm, ym = x[tr].mean(axis=0), y[tr].mean(axis=0)
    xc = x[tr] - xm
    coef = np.linalg.solve(xc.T @ xc + np.eye(2), xc.T @ (y[tr] - ym))
    expected = (x[te] - xm) @ coef + ym
    assert np.array([r["prediction"] for r in run["rows"]]) == pytest.approx(expected)
    assert run["result"]["targets"] == ["azimuth", "power"]


def test_unlabeled_inference_does_not_train_or_score():
    train = _project("logistic")
    model = run_predictor(train)["artifacts"]["model"]
    inst = deepcopy(train)
    inst["action"] = "ml-predict"
    inst["predictor_model"] = model
    inst["dataset"] = {"schema": "waveflow-ml-v1", "columns": ["angle", "range"],
                       "rows": [[-40, 5], [0, 5], [40, 5]]}
    report = run_predictor(inst)
    assert [r["prediction"] for r in report["rows"]] == ["left", "middle", "right"]
    assert all(r["actual"] is None for r in report["rows"])
    assert "accuracy" not in report["result"]
    assert report["result"]["scored_rows"] == 0
    assert report["result"]["training_performed"] is False


def test_duplicate_feature_groups_never_overlap_without_capture_ids():
    data = _project("ridge", "regression", grouped=False)
    data["dataset"]["rows"] += deepcopy(data["dataset"]["rows"][:15])
    run = run_predictor(data)
    assert run["result"]["split_strategy"] == "duplicate-feature-group-holdout"
    assert run["result"]["duplicate_feature_overlap"] == 0
    assert run["result"]["group_overlap"] == 0


def test_group_splits_reject_impossible_duplicate_overlap():
    data = _project("ridge", "regression")
    rows = [r.copy() for r in data["dataset"]["rows"][:8]]
    data["dataset"]["rows"] = [r[:5] + [f"g{i}"] for i in range(2) for r in rows]
    with pytest.raises(ValidationError, match="disjoint"):
        run_predictor(data)


@pytest.mark.parametrize("mutation", [
    lambda p: p["edges"].pop(0),
    lambda p: p["edges"][1].update(sourceHandle="sensor-out"),
    lambda p: p["edges"].append(deepcopy(p["edges"][0])),
    lambda p: p["nodes"].append({"id": "ML2", "type": "ml-predictor"}),
    lambda p: p["nodes"][2]["params"].update(features="range,beam"),
    lambda p: p["nodes"][2]["params"].update(groupColumn="range"),
    lambda p: p["nodes"][1]["params"].update(method="custom"),
    lambda p: p["nodes"][2]["params"].update(algorithm="ridge"),
    lambda p: p["dataset"]["rows"][0].__setitem__(0, "NaN"),
    lambda p: p["dataset"]["rows"][0].__setitem__(0, True),
    lambda p: p["dataset"]["rows"][0].__setitem__(0, 10**400),
    lambda p: p["dataset"]["columns"].append("range"),
    lambda p: p["dataset"].update(schema="unknown"),
    lambda p: p["dataset"]["rows"][0].pop(),
])
def test_invalid_graph_or_dataset_rejected(mutation):
    data = _project()
    mutation(data)
    with pytest.raises(ValidationError):
        run_predictor(data)


@pytest.mark.parametrize("mutation", [
    lambda m: m.update(schema="pickle"),
    lambda m: m.update(features=["angle", "range"]),
    lambda m: m.update(task="regression"),
    lambda m: m["preprocessing"]["scale"].__setitem__(0, 0),
    lambda m: m["preprocessing"].update(method="none"),
    lambda m: m["parameters"]["trees"][0]["left"].__setitem__(0, 0),
    lambda m: m["parameters"]["trees"][0]["feature"].__setitem__(0, 100),
    lambda m: m["parameters"]["trees"][0]["value"][0].__setitem__(0, float("nan")),
    lambda m: m["parameters"]["classes"].reverse(),
])
def test_malformed_frozen_artifacts_rejected(mutation):
    data = _project()
    data["predictor_model"] = run_predictor(data)["artifacts"]["model"]
    data["action"] = "ml-predict"
    mutation(data["predictor_model"])
    with pytest.raises(ValidationError):
        run_predictor(data)


def test_optional_beam_controller_preserves_explicit_selected_target_and_ris():
    data = _project("ridge", "regression")
    data["nodes"].extend([
        {"id": "Controller", "type": "controller", "params": {
            "policy": "predicted-azimuth", "predictionRow": 3, "target": "azimuth"}},
        {"id": "RIS1", "type": "ris", "params": {}},
        {"id": "AP1", "type": "ap", "params": {}},
    ])
    data["edges"].extend([
        {"source": "ML", "target": "Controller", "sourceHandle": "control-out", "targetHandle": "control-in"},
        {"source": "Controller", "target": "RIS1", "sourceHandle": "control-out", "targetHandle": "control-in"},
        {"source": "AP1", "target": "RIS1", "sourceHandle": "rf-out", "targetHandle": "rf-in"},
    ])
    report = run_predictor(data)
    assert report["artifacts"]["beam_controller"] == {
        "controller_id": "Controller", "ris_id": "RIS1", "policy": "predicted-azimuth",
        "predictionRow": 3, "target": "azimuth"}
    data["edges"].pop(-2)
    with pytest.raises(ValidationError, match="one wired RIS"):
        run_predictor(data)


@pytest.mark.parametrize(("algorithm", "task"), [
    ("decision-tree", "classification"), ("decision-tree", "regression"),
    ("random-forest", "classification"), ("random-forest", "regression"),
    ("knn", "classification"), ("knn", "regression"),
    ("logistic", "classification"), ("ridge", "regression"),
    ("mlp", "classification"), ("mlp", "regression"),
])
def test_portable_predictions_match_independent_native_estimator(algorithm, task):
    """Independently fit the documented estimator on the exact train indices."""
    import warnings
    from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
    from sklearn.linear_model import LogisticRegression, Ridge
    from sklearn.neural_network import MLPClassifier, MLPRegressor
    from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor
    from sklearn.neighbors import KNeighborsClassifier, KNeighborsRegressor
    from sklearn.exceptions import ConvergenceWarning
    from threadpoolctl import threadpool_limits

    data = _project(algorithm, task)
    run = run_predictor(data)
    split, saved = run["artifacts"]["split"], run["artifacts"]["model"]
    tr, te = split["train_indices"], split["test_indices"]
    x = np.array([[float(v) for v in r[:2]] for r in data["dataset"]["rows"]])
    x = (x - saved["preprocessing"]["offset"]) / saved["preprocessing"]["scale"]
    classification = task == "classification"
    y = (np.array([r[2] for r in data["dataset"]["rows"]]) if classification
         else np.array([r[3:5] for r in data["dataset"]["rows"]]))
    if algorithm == "decision-tree":
        estimator = (DecisionTreeClassifier if classification else DecisionTreeRegressor)(max_depth=8, random_state=17)
    elif algorithm == "random-forest":
        estimator = (RandomForestClassifier if classification else RandomForestRegressor)(n_estimators=24, max_depth=8, random_state=17, n_jobs=1)
    elif algorithm == "knn":
        estimator = (KNeighborsClassifier if classification else KNeighborsRegressor)(n_neighbors=5)
    elif algorithm == "logistic":
        estimator = LogisticRegression(max_iter=200, random_state=17)
    elif algorithm == "ridge":
        estimator = Ridge(alpha=1.)
    else:
        estimator = (MLPClassifier if classification else MLPRegressor)(hidden_layer_sizes=(16,), activation="relu", max_iter=200, random_state=17)
    with warnings.catch_warnings(), threadpool_limits(limits=1):
        warnings.simplefilter("ignore", ConvergenceWarning)
        estimator.fit(x[tr], y[tr])
        expected = estimator.predict(x[te])
    actual = np.array([r["prediction"] for r in run["rows"]])
    if classification:
        assert np.array_equal(actual, expected)
    else:
        assert actual == pytest.approx(expected, abs=1e-10, rel=1e-10)

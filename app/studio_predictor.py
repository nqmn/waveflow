"""Bounded, standalone supervised ML graph for WaveFlow Studio.

Training and frozen inference are separate actions. Model artifacts are inert,
validated JSON numeric arrays, never pickle, scripts, paths or imported Python.
The graph executor intentionally implements one tabular ML chain; it does not
claim arbitrary sensor/RF graph execution or automatic feature extraction.
"""
from hashlib import sha256
import json
import math
from time import perf_counter

import numpy as np

from app.validators import ValidationError

DATASET_SCHEMA = "waveflow-ml-v1"
MODEL_SCHEMA = "waveflow-predictor-v1"
MAX_ROWS = 5000
MAX_COLUMNS = 64
MAX_FEATURES = 32
MAX_TARGETS = 8
MAX_CLASSES = 32
MAX_TREES = 24
MAX_TREE_NODES = 511
METHODS = {"none", "standardize", "minmax"}
ALGORITHMS = {
    "decision-tree": {"classification", "regression"},
    "random-forest": {"classification", "regression"},
    "knn": {"classification", "regression"},
    "logistic": {"classification"},
    "ridge": {"regression"},
    "mlp": {"classification", "regression"},
}


def _require(condition, message):
    if not condition:
        raise ValidationError(message)


def _dict(value, name):
    _require(isinstance(value, dict), f"{name} must be an object")
    return value


def _number(value, name, low=-1e12, high=1e12, integer=False):
    _require(not isinstance(value, bool), f"{name} must be numeric")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValidationError(f"{name} must be numeric") from None
    _require(math.isfinite(number) and low <= number <= high, f"{name} must be finite and between {low} and {high}")
    if integer:
        _require(number == int(number), f"{name} must be an integer")
        return int(number)
    return number


def _string(value, name):
    _require(isinstance(value, str) and bool(value.strip()) and len(value) <= 128,
             f"{name} must be a nonempty string (maximum 128 characters)")
    return value


def _names(value, name, limit, csv=False):
    if csv:
        _require(isinstance(value, str), f"{name} must be a comma-separated column list")
        value = [v.strip() for v in value.split(",")]
    _require(isinstance(value, list) and 1 <= len(value) <= limit,
             f"{name} must contain 1–{limit} columns")
    result = [_string(v, name) for v in value]
    _require(len(set(result)) == len(result), f"{name} must not contain duplicate columns")
    return result


def _config(data):
    """Resolve graph topology from wiring, not node placement or array order."""
    nodes = data.get("nodes")
    edges = data.get("edges")
    _require(isinstance(nodes, list) and isinstance(edges, list), "Predictor requires project nodes and edges")
    _require(len(nodes) <= 128 and len(edges) <= 256, "Predictor project exceeds graph limits")
    by_kind = {}
    by_id = {}
    for raw in nodes:
        n = _dict(raw, "Node")
        ident = _string(n.get("id"), "Node ID")
        _require(ident not in by_id, "Duplicate node ID")
        by_id[ident] = n
        kind = n.get("type")
        _require(isinstance(kind, str), "Node type must be a string")
        by_kind.setdefault(kind, []).append(ident)
    sources = by_kind.get("data-input", []) + by_kind.get("dataset-generator", [])
    _require(len(sources) == 1, "Predictor graph needs exactly one data-input or dataset-generator component")
    for kind in ("features", "ml-predictor"):
        _require(len(by_kind.get(kind, [])) == 1,
                 f"Predictor graph needs exactly one {kind} component")
    for kind in ("prediction-output", "controller"):
        _require(len(by_kind.get(kind, [])) <= 1, f"Predictor graph supports at most one {kind}")
    source = sources[0]
    features, predictor = (by_kind[kind][0] for kind in ("features", "ml-predictor"))
    output = next(iter(by_kind.get("prediction-output", [])), None)
    controller = next(iter(by_kind.get("controller", [])), None)
    required = [(source, features, "sensor-out", "sensor-in"),
                (features, predictor, "ml-out", "ml-in")]
    if output:
        required.append((predictor, output, "control-out", "control-in"))
    if controller:
        required.append((predictor, controller, "control-out", "control-in"))

    active = set(filter(None, (source, features, predictor, output, controller)))
    wires = []
    controller_ris = None
    for edge in edges:
        edge = _dict(edge, "Edge")
        a, b = edge.get("source"), edge.get("target")
        _require(isinstance(a, str) and isinstance(b, str) and a in by_id and b in by_id,
                 "Predictor wire endpoints must exist")
        if a not in active and b not in active:
            continue  # RF topology is not evaluated by tabular ML.
        wire = (a, b, edge.get("sourceHandle"), edge.get("targetHandle"))
        if controller and a == controller and by_id[b].get("type") == "ris":
            _require(controller_ris is None and wire[2:] == ("control-out", "control-in"),
                     "Beam controller must wire once to one RIS control input")
            controller_ris = b
            continue
        _require(wire in required, "Unsupported wire in predictor graph; use the documented typed chain")
        _require(wire not in wires, "Duplicate wire in predictor graph")
        wires.append(wire)
    _require(all(wire in wires for wire in required),
             "Predictor graph is disconnected; wire Data Input or Dataset Generator → Preprocessing → ML Predictor and any output")
    if controller:
        _require(controller_ris is not None, "Beam controller needs one wired RIS")
        competing = [e for e in edges if e.get("target") == controller_ris and e.get("targetHandle") == "control-in"]
        _require(len(competing) == 1, "RIS control input has competing wires")

    prep = _dict(by_id[features].get("params", {}), "Preprocessing parameters")
    p = _dict(by_id[predictor].get("params", {}), "Predictor parameters")
    method = prep.get("method", "standardize")
    task, algorithm = p.get("task", "classification"), p.get("algorithm", "decision-tree")
    _require(isinstance(method, str) and method in METHODS, "Preprocessing must be none, standardize or minmax")
    _require(isinstance(task, str) and task in {"classification", "regression"}, "Task must be classification or regression")
    _require(isinstance(algorithm, str) and algorithm in ALGORITHMS and task in ALGORITHMS[algorithm],
             "Unsupported algorithm/task combination")
    fields = _names(p.get("features"), "Features", MAX_FEATURES, csv=True)
    targets = _names(p.get("targets"), "Targets", 1 if task == "classification" else MAX_TARGETS, csv=True)
    _require(set(fields).isdisjoint(targets), "Targets must not also be features (label leakage)")
    group = p.get("groupColumn", "")
    _require(isinstance(group, str), "groupColumn must be a column name")
    group = group.strip()
    if group:
        _string(group, "Group column")
        _require(group not in fields and group not in targets, "Group column must not be used as a feature or target")
    split_mode = p.get("splitMode", "auto")
    _require(isinstance(split_mode, str) and split_mode in {"auto", "group", "chronological"},
             "splitMode must be auto, group or chronological")
    cfg = {"algorithm": algorithm, "task": task, "features": fields, "targets": targets,
           "method": method, "groupColumn": group, "splitMode": split_mode,
           "seed": _number(p.get("seed", 42), "Predictor seed", 0, 2**32 - 1, integer=True),
           "testFraction": _number(p.get("testFraction", .2), "Test fraction", .1, .5)}
    beam = None
    if controller:
        cp = _dict(by_id[controller].get("params", {}), "Beam controller parameters")
        _require(cp.get("policy") == "predicted-azimuth", "ML beam controller policy must be predicted-azimuth")
        _require(task == "regression", "Predicted azimuth controller requires a regression predictor")
        target = cp.get("target") or targets[0]
        _require(target in targets, "Beam controller target must be one of the predictor target columns")
        _require(target != "best_angle", "Native builder best_angle is a local deflection, not absolute azimuth; use an explicitly converted azimuth target")
        beam = {"controller_id": controller, "ris_id": controller_ris, "policy": "predicted-azimuth",
                "predictionRow": _number(cp.get("predictionRow", 0), "Prediction row", 0, MAX_ROWS - 1, integer=True),
                "target": target}
    return cfg, beam


def _dataset(data, cfg, training):
    d = _dict(data.get("dataset"), "Dataset")
    _require(d.get("schema") == DATASET_SCHEMA, f"Dataset schema must be {DATASET_SCHEMA}")
    columns = _names(d.get("columns"), "Dataset columns", MAX_COLUMNS)
    rows = d.get("rows")
    _require(isinstance(rows, list) and (8 if training else 1) <= len(rows) <= MAX_ROWS,
             f"Dataset needs {'8' if training else '1'}–{MAX_ROWS} rows")
    for row in rows:
        _require(isinstance(row, list) and len(row) == len(columns), "Dataset rows must match column count")
        for v in row:
            _require((isinstance(v, str) and len(v) <= 1024) or
                     (isinstance(v, (int, float)) and not isinstance(v, bool)),
                     "Dataset cells must be finite numbers or bounded strings")
            if not isinstance(v, str):
                _number(v, "Dataset numeric cell")
    idx = {name: i for i, name in enumerate(columns)}
    _require(all(name in idx for name in cfg["features"]), "Dataset missing required feature columns")
    x = np.array([[_number(row[idx[f]], f"Feature {f}") for f in cfg["features"]] for row in rows])
    has_targets = all(name in idx for name in cfg["targets"])
    _require(has_targets or not training, "Training dataset missing target columns")
    y = None
    if has_targets:
        if cfg["task"] == "classification":
            y = np.array([_string(str(row[idx[cfg["targets"][0]]]).strip(), "Class label") for row in rows])
            _require(len(set(y)) <= MAX_CLASSES, f"Classification supports at most {MAX_CLASSES} classes")
        else:
            y = np.array([[_number(row[idx[t]], f"Target {t}") for t in cfg["targets"]] for row in rows])
    groups = None
    if training and cfg["groupColumn"]:
        _require(cfg["groupColumn"] in idx, "Dataset missing requested group column")
        groups = np.array([_string(str(row[idx[cfg["groupColumn"]]]).strip(), "Group value") for row in rows])
    return x, y, groups


def _split(x, y, groups, cfg):
    """Group-disjoint holdout when group IDs exist; detect exact feature duplicates."""
    from sklearn.model_selection import GroupShuffleSplit, train_test_split

    index = np.arange(len(x))
    _, feature_group = np.unique(x, axis=0, return_inverse=True)
    feature_group = feature_group.reshape(-1)
    if groups is not None:
        strategy = "group-holdout"
        _require(len(set(groups)) >= 2, "Grouped holdout needs at least two groups")
    elif len(set(feature_group)) < len(x):
        groups = feature_group
        strategy = "duplicate-feature-group-holdout"
        _require(len(set(groups)) >= 2, "Dataset needs at least two distinct feature vectors")
    else:
        strategy = "stratified-row-holdout" if cfg["task"] == "classification" else "row-holdout"
    if groups is not None:
        # Select the first valid prespecified split of up to 32 deterministic
        # candidates, only checking class coverage in training (never scores).
        splitter = GroupShuffleSplit(n_splits=32, test_size=cfg["testFraction"], random_state=cfg["seed"])
        selected = None
        for train, test in splitter.split(x, y, groups):
            if len(train) < 4 or not len(test):
                continue
            if cfg["task"] == "classification" and set(y[train]) != set(y):
                continue
            if set(feature_group[train]).intersection(feature_group[test]):
                continue
            selected = (train, test)
            break
        _require(selected is not None,
                 "Cannot create a disjoint usable grouped holdout. Check groups, duplicate feature vectors and class coverage.")
        train, test = selected
    else:
        stratify = y if cfg["task"] == "classification" else None
        try:
            train, test = train_test_split(index, test_size=cfg["testFraction"],
                                           random_state=cfg["seed"], stratify=stratify)
        except ValueError as exc:
            raise ValidationError(f"Cannot stratify holdout: {exc}") from None
    train, test = np.sort(train), np.sort(test)
    _require(len(train) >= 4 and len(test) >= 1, "Holdout must leave at least four training rows and one test row")
    _require(cfg["task"] != "classification" or len(set(y[train])) >= 2, "Classification needs at least two training classes")
    group_overlap = len(set(groups[train]).intersection(groups[test])) if groups is not None else None
    feature_overlap = len(set(feature_group[train]).intersection(feature_group[test]))
    _require(feature_overlap == 0, "Exact feature-vector overlap across the holdout")
    return train, test, strategy, group_overlap, feature_overlap


def _preprocess(x, method):
    if method == "standardize":
        offset, scale = x.mean(axis=0), x.std(axis=0)
    elif method == "minmax":
        offset, scale = x.min(axis=0), np.ptp(x, axis=0)
    else:
        offset, scale = np.zeros(x.shape[1]), np.ones(x.shape[1])
    scale = np.where(scale == 0, 1.0, scale)
    return {"method": method, "offset": offset.tolist(), "scale": scale.tolist()}


def _array(raw, shape, name, bound=1e15):
    # Object input and strict type check prevent coercing strings/bools in artifacts.
    try:
        obj = np.asarray(raw, dtype=object)
        _require(obj.shape == shape, f"{name} shape must be {shape}")
        _require(all(isinstance(v, (float, int)) and not isinstance(v, bool) for v in obj.flat),
                 f"{name} must contain JSON numbers")
        out = obj.astype(float)
    except (TypeError, ValueError, OverflowError):
        raise ValidationError(f"{name} must be a rectangular numeric array") from None
    _require(np.isfinite(out).all() and np.max(np.abs(out), initial=0) <= bound,
             f"{name} contains nonfinite or out-of-bounds values")
    return out


def _transform(x, prep, fields):
    n = len(fields)
    offset = _array(prep.get("offset"), (n,), "Preprocessing offset")
    scale = _array(prep.get("scale"), (n,), "Preprocessing scale")
    _require((scale > 0).all(), "Preprocessing scale must be positive")
    if prep.get("method") == "none":
        _require((offset == 0).all() and (scale == 1).all(), "None preprocessing must be identity")
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        z = (x - offset) / scale
    _require(np.isfinite(z).all() and np.max(np.abs(z), initial=0) <= 1e15,
             "Preprocessed feature range is too large; check numeric units and model scale")
    return z


def _tree_artifact(estimator, task):
    tree = estimator.tree_
    if task == "classification":
        values = tree.value[:, 0, :]
    else:
        values = tree.value[:, :, 0]
    return {"left": tree.children_left.tolist(), "right": tree.children_right.tolist(),
            "feature": tree.feature.tolist(), "threshold": tree.threshold.tolist(),
            "value": values.tolist()}


def _train(x, y, cfg):
    try:
        from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
        from sklearn.linear_model import LogisticRegression, Ridge
        from sklearn.neural_network import MLPClassifier, MLPRegressor
        from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor
        from sklearn.neighbors import KNeighborsClassifier, KNeighborsRegressor
        from sklearn.exceptions import ConvergenceWarning
        from threadpoolctl import threadpool_limits
    except ImportError:
        raise ValidationError("Install WaveFlow's web extra for scikit-learn predictor support") from None
    import warnings

    task, algorithm, seed = cfg["task"], cfg["algorithm"], cfg["seed"]
    classification = task == "classification"
    labels = y if classification or y.shape[1] > 1 else y[:, 0]
    params = {}
    notes = []
    if algorithm == "decision-tree":
        estimator = (DecisionTreeClassifier if classification else DecisionTreeRegressor)(max_depth=8, random_state=seed)
    elif algorithm == "random-forest":
        estimator = (RandomForestClassifier if classification else RandomForestRegressor)(
            n_estimators=MAX_TREES, max_depth=8, random_state=seed, n_jobs=1)
    elif algorithm == "logistic":
        estimator = LogisticRegression(max_iter=200, random_state=seed)
    elif algorithm == "ridge":
        estimator = Ridge(alpha=1.0)
    elif algorithm == "knn":
        _require(len(x) <= 2000, "KNN artifact supports at most 2000 training rows")
        estimator = (KNeighborsClassifier if classification else KNeighborsRegressor)(n_neighbors=min(5, len(x)))
    else:
        estimator = (MLPClassifier if classification else MLPRegressor)(
            hidden_layer_sizes=(16,), activation="relu", max_iter=200, random_state=seed)
    # Thread counts are bounded and convergence warnings surfaced in the evidence.
    with warnings.catch_warnings(record=True) as caught, threadpool_limits(limits=1):
        warnings.simplefilter("always", ConvergenceWarning)
        try:
            estimator.fit(x, labels)
        except (ValueError, OverflowError, FloatingPointError) as exc:
            raise ValidationError(f"Model training failed: {exc}") from None
    if any(issubclass(w.category, ConvergenceWarning) for w in caught):
        notes.append("Training reached its iteration limit before convergence; evaluate held-out metrics before use.")
    if classification:
        params["classes"] = estimator.classes_.tolist()
    if algorithm == "decision-tree":
        params["trees"] = [_tree_artifact(estimator, task)]
    elif algorithm == "random-forest":
        params["trees"] = [_tree_artifact(e, task) for e in estimator.estimators_]
    elif algorithm in {"logistic", "ridge"}:
        params["coef"] = np.atleast_2d(estimator.coef_).tolist()
        params["intercept"] = np.atleast_1d(estimator.intercept_).tolist()
    elif algorithm == "knn":
        params.update({"examples": x.tolist(), "labels": y.tolist(), "k": estimator.n_neighbors})
    else:
        params.update({"weights": [w.tolist() for w in estimator.coefs_],
                       "biases": [b.tolist() for b in estimator.intercepts_]})
    return params, notes


def _classes(params):
    value = params.get("classes")
    _require(isinstance(value, list) and 2 <= len(value) <= MAX_CLASSES, "Model needs between 2 and 32 class labels")
    result = [_string(v, "Class label") for v in value]
    _require(result == sorted(set(result)), "Class labels must be unique and ordered")
    return np.array(result)


def _tree_predict(raw, x, outcols, classification):
    tree = _dict(raw, "Tree")
    left = tree.get("left")
    _require(isinstance(left, list) and 1 <= len(left) <= MAX_TREE_NODES, "Invalid tree node count")
    count = len(left)
    l, r, f = (_array(tree.get(key), (count,), f"Tree {key}") for key in ("left", "right", "feature"))
    _require(all(np.equal(a, a.astype(int)).all() for a in (l, r, f)), "Tree indices must be integers")
    l, r, f = l.astype(int), r.astype(int), f.astype(int)
    threshold = _array(tree.get("threshold"), (count,), "Tree thresholds")
    values = _array(tree.get("value"), (count, outcols), "Tree outputs")
    indegree = np.zeros(count, dtype=int)
    depth = np.zeros(count, dtype=int)
    for node, (a, b) in enumerate(zip(l, r)):
        if a == b == -1:
            _require(f[node] == -2, "Invalid tree leaf")
        else:
            _require(node < a < count and node < b < count and a != b and 0 <= f[node] < x.shape[1],
                     "Invalid or cyclic tree branch")
            indegree[[a, b]] += 1
            depth[[a, b]] = depth[node] + 1
    _require(indegree[0] == 0 and (indegree[1:] == 1).all() and depth.max() <= 8,
             "Tree contains unreachable nodes, shared children or excess depth")
    # sklearn's tree implementation casts input features to float32.
    z = x.astype(np.float32)
    at = np.zeros(len(x), dtype=int)
    for _ in range(9):
        active = np.flatnonzero(l[at] >= 0)
        if not len(active):
            break
        n = at[active]
        at[active] = np.where(z[active, f[n]] <= threshold[n], l[n], r[n])
    result = values[at]
    if classification:
        _require((values >= 0).all() and (values.sum(axis=1) > 0).all(), "Invalid class probabilities in tree")
        result = result / result.sum(axis=1, keepdims=True)
    return result


def _frozen(model, cfg, x):
    model = _dict(model, "Predictor model")
    _require(model.get("schema") == MODEL_SCHEMA, f"Model schema must be {MODEL_SCHEMA}")
    for key in ("algorithm", "task", "features", "targets"):
        _require(model.get(key) == cfg[key], f"Model {key} does not match configured predictor")
    prep = _dict(model.get("preprocessing"), "Model preprocessing")
    _require(prep.get("method") == cfg["method"], "Model preprocessing method does not match wired preprocessing")
    z = _transform(x, prep, cfg["features"])
    p = _dict(model.get("parameters"), "Model parameters")
    algorithm, classification = cfg["algorithm"], cfg["task"] == "classification"
    classes = _classes(p) if classification else None
    nfeat, nout = z.shape[1], len(classes) if classification else len(cfg["targets"])
    if algorithm in {"decision-tree", "random-forest"}:
        trees = p.get("trees")
        expected = 1 if algorithm == "decision-tree" else MAX_TREES
        _require(isinstance(trees, list) and len(trees) == expected, f"Expected {expected} trees")
        scores = sum((_tree_predict(t, z, nout, classification) for t in trees)) / expected
    elif algorithm in {"logistic", "ridge"}:
        outputs = 1 if classification and nout == 2 else nout
        coef = _array(p.get("coef"), (outputs, nfeat), "Linear coefficients")
        bias = _array(p.get("intercept"), (outputs,), "Linear intercept")
        scores = z @ coef.T + bias
        if classification and nout == 2:
            return classes[(scores[:, 0] > 0).astype(int)]
    elif algorithm == "knn":
        examples = p.get("examples")
        _require(isinstance(examples, list) and 4 <= len(examples) <= 2000, "Invalid KNN training example count")
        examples = _array(examples, (len(examples), nfeat), "KNN training examples")
        k = p.get("k")
        _require(isinstance(k, int) and not isinstance(k, bool) and k == min(5, len(examples)), "Invalid KNN neighbor count")
        labels = p.get("labels")
        if classification:
            _require(isinstance(labels, list) and len(labels) == len(examples)
                     and all(isinstance(v, str) and v in classes for v in labels), "Invalid KNN class labels")
            labels = np.searchsorted(classes, labels)
        else:
            labels = _array(labels, (len(examples), nout), "KNN targets")
        # Bounded batches avoid a giant samples × samples × features allocation.
        scores = []
        for start in range(0, len(z), 32):
            dist = ((z[start:start+32, None, :] - examples[None, :, :])**2).sum(axis=2)
            neighbors = np.argsort(dist, kind="stable", axis=1)[:, :k]
            if classification:
                scores.extend(np.bincount(labels[n], minlength=nout) for n in neighbors)
            else:
                scores.extend(labels[neighbors].mean(axis=1))
        scores = np.asarray(scores)
    elif algorithm == "mlp":
        weights, biases = p.get("weights"), p.get("biases")
        _require(isinstance(weights, list) and len(weights) == 2 and isinstance(biases, list) and len(biases) == 2,
                 "MLP must contain the supported two dense layers")
        outputs = 1 if classification and nout == 2 else nout
        w0 = _array(weights[0], (nfeat, 16), "MLP hidden weights")
        b0 = _array(biases[0], (16,), "MLP hidden bias")
        w1 = _array(weights[1], (16, outputs), "MLP output weights")
        b1 = _array(biases[1], (outputs,), "MLP output bias")
        scores = np.maximum(z @ w0 + b0, 0) @ w1 + b1
        if classification and nout == 2:
            _require(np.isfinite(scores).all(), "MLP produced nonfinite scores")
            return classes[(scores[:, 0] > 0).astype(int)]
    else:
        raise ValidationError("Unsupported predictor model")
    _require(np.isfinite(scores).all(), "Predictor produced nonfinite scores")
    return classes[np.argmax(scores, axis=1)] if classification else scores


def _scores(y, pred, cfg):
    if y is None:
        return {}
    try:
        from sklearn.metrics import accuracy_score, precision_recall_fscore_support, mean_absolute_error, mean_squared_error, r2_score
    except ImportError:
        raise ValidationError("Install WaveFlow's web extra for predictor scoring") from None
    if cfg["task"] == "classification":
        precision, recall, f1, _ = precision_recall_fscore_support(y, pred, average="macro", zero_division=0)
        return {"accuracy": float(accuracy_score(y, pred)), "precision_macro": float(precision),
                "recall_macro": float(recall), "f1_macro": float(f1)}
    result = {"mae": float(mean_absolute_error(y, pred)),
              "rmse": float(np.sqrt(mean_squared_error(y, pred))),
              "r2": float(r2_score(y, pred)) if len(y) > 1 else None}
    result["per_target"] = {target: {"mae": float(mean_absolute_error(y[:, i], pred[:, i])),
                                    "rmse": float(np.sqrt(mean_squared_error(y[:, i], pred[:, i])))}
                            for i, target in enumerate(cfg["targets"])}
    return result


def _plain(value, task):
    if task == "classification":
        return str(value)
    row = value.tolist()
    return row[0] if len(row) == 1 else row


def _canonical(value):
    # JavaScript's JSON.stringify represents 0.0 and 0 identically. Use a
    # canonical numeric form so the same frozen parameters produce the same
    # fingerprint and encoded size after browser export/import.
    def normalize(v):
        if isinstance(v, dict):
            return {k: normalize(x) for k, x in v.items()}
        if isinstance(v, list):
            return [normalize(x) for x in v]
        if isinstance(v, float) and math.isfinite(v) and v.is_integer() and abs(v) < 2**53:
            return int(v)
        return v
    try:
        return json.dumps(normalize(value), sort_keys=True, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode()
    except (TypeError, ValueError, OverflowError):
        raise ValidationError("Model artifact is not finite JSON") from None


def run_predictor(data):
    """Execute a typed, user-wired ML train or predict action without shared state."""
    cfg, beam = _config(data)
    action = data.get("action")
    _require(action in {"ml-train", "ml-predict"}, "Predictor action must be ml-train or ml-predict")
    training = action == "ml-train"
    from app.studio_csi_sequence import (
        is_raw_csi, is_csi_sequence, validate_sequence, validate_model_contract,
        split_sequence, csi_scores,
    )
    dataset = _dict(data.get("dataset"), "Dataset")
    _require(not is_raw_csi(dataset),
             "Prepare raw CSI into history/future windows (csi-window) before training or prediction")
    x, y, groups = _dataset(data, cfg, training)
    csi = validate_sequence(dataset, cfg, training, _number) if is_csi_sequence(dataset) else None
    if csi is not None:
        _require(beam is None, "Complex CSI targets cannot be sent to the predicted-azimuth beam controller")
        groups = csi.groups if training else None
    elif cfg["splitMode"] != "auto" and training:
        _require(cfg["splitMode"] == "group" and groups is not None,
                 "Chronological splitting requires CSI sequence windows; grouped tabular splitting needs groupColumn")
    warnings = ["Tabular ML evaluates supplied features and labels; it does not authenticate measured data or execute live sensors.",
                "Inference latency is measured host wall-clock time, including artifact validation and transform (batch average), not a device benchmark."]
    # Native CLI builder columns can expose the geometric target directly or
    # describe an already aligned link. Do not imply an independent RF predictor.
    is_canvas = {"sample_index", "channel_seed", "best_ris_index", "beam_azimuth_deg", "best_snr_db"}.issubset(dataset["columns"])
    if csi is not None:
        warnings.append("CSI forecasting uses only historical CSI and optional observed sensor coordinates. Time and trajectory IDs define splitting, not model features. Generated or imported CSI does not authenticate physical measurements.")
        warnings.append("NMSE is pooled over selected CSI components and supplied truth energy; a null dB value means undefined or exact zero error. Complex RMSE and per-channel metrics require paired real and imaginary components. Complex RMSE is reported in dataset-scaled and physical channel units.")
    elif is_canvas:
        warnings.append("Canvas dataset labels are simulated automatic-geometry outputs. Suggested position features assume independent position sensing, not a UE-blind RF predictor. Row holdout within one scene does not validate a new scene or hardware.")
        diagnostics = {"best_ris_index", "beam_azimuth_deg", "best_snr_db", "sample_index", "channel_seed"}
        if any(f in diagnostics or f.startswith("ris") and f.endswith(("_snr_db", "_power_dbm", "_applied_azimuth_deg", "_normal_deg", "_engine", "_fallback", "_wall_loss_db")) for f in cfg["features"]):
            warnings.append("Selected canvas features include post-selection RF/beam diagnostics or generation IDs; these may leak labels or be unavailable at prediction time.")
    elif dataset.get("source_kind") == "generated-rf" or (
        "best_angle" in dataset["columns"] and {"aoa_sin", "aod_sin"}.issubset(dataset["columns"])
    ):
        warnings.append("RF dataset builder best_angle represents local beam deflection, not absolute azimuth. Generated labels are simulated, not hardware measurements.")
        retrospective = {"ue_x", "ue_y", "ue_z", "aod_sin", "aod_cos", "snr_dB", "rssi_dBm",
                         "geo_angle", "oracle_gain_dB", "geo_gain_dB"}
        if "d_ris_ue" in cfg["features"]:
            warnings.append("RIS-to-UE distance is valid for inference only when an independent range or position measurement is available.")
        if retrospective.intersection(cfg["features"]):
            warnings.append("Selected features include UE geometry, aligned-link or oracle diagnostics; verify availability before beam selection. Recovering a geometric label is not independent RF performance.")
    artifacts = {}
    result = {"algorithm": cfg["algorithm"], "task": cfg["task"], "feature_count": len(cfg["features"]),
              "target_count": len(cfg["targets"]), "features": cfg["features"], "targets": cfg["targets"],
              "training_performed": training}
    if csi is not None:
        result.update(csi.contract)
    purged, split_details = np.asarray([], dtype=int), {}
    if training:
        try:
            if csi is not None:
                train, test, strategy, group_overlap, feature_overlap, purged, split_details = split_sequence(
                    x, y, csi, cfg, _split)
            else:
                train, test, strategy, group_overlap, feature_overlap = _split(x, y, groups, cfg)
        except ImportError:
            raise ValidationError("Install WaveFlow's web extra for scikit-learn predictor support") from None
        prep = _preprocess(x[train], cfg["method"])
        start = perf_counter()
        parameters, notes = _train(_transform(x[train], prep, cfg["features"]), y[train], cfg)
        result["training_ms"] = (perf_counter() - start) * 1e3
        model = {"schema": MODEL_SCHEMA, "algorithm": cfg["algorithm"], "task": cfg["task"],
                 "features": cfg["features"], "targets": cfg["targets"],
                 "preprocessing": prep, "parameters": parameters}
        if csi is not None:
            model["csi_sequence"] = csi.contract
        result.update({"train_rows": len(train), "test_rows": len(test), "split_strategy": strategy,
                       "group_overlap": group_overlap, "duplicate_feature_overlap": feature_overlap,
                       "seed": cfg["seed"]})
        artifacts["split"] = {"train_indices": train.tolist(), "test_indices": test.tolist(),
                              "strategy": strategy, "seed": cfg["seed"],
                              "group_column": "trajectory_id" if csi is not None else cfg["groupColumn"],
                              "dataset_sha256": sha256(_canonical(data["dataset"])).hexdigest()}
        if groups is not None:
            artifacts["split"].update(train_groups=sorted(set(map(str, groups[train]))),
                                      test_groups=sorted(set(map(str, groups[test]))))
        if csi is not None:
            result.update(split_details)
            artifacts["split"].update(split_details, purged_indices=purged.tolist())
            if strategy == "csi-chronological-purged":
                warnings.append("Chronological holdout tests later nonoverlapping time windows within the same trajectory, not generalization to an unseen trajectory/site.")
            else:
                warnings.append("Trajectory holdout tests disjoint declared trajectories; it does not establish independence across installation sites or authenticate imported trajectory IDs.")
            if feature_overlap:
                warnings.append("Some disjoint temporal windows have identical observed feature values; report this separately from frame overlap.")
        elif groups is None:
            warnings.append("No capture/group IDs supplied. Row holdout (or duplicate-feature grouping) cannot establish independence across sessions or trajectories.")
        warnings.extend(notes)
        index = test
    else:
        model = _dict(data.get("predictor_model"), "Frozen predictor model")
        if csi is not None:
            validate_model_contract(csi, model)
        else:
            _require("csi_sequence" not in model, "Frozen CSI model requires prepared CSI sequence data")
        index = np.arange(len(x))
        result.update({"train_rows": 0, "test_rows": 0, "split_strategy": "frozen-inference"})
        warnings.append("Frozen model used without refitting. Scores on supplied truth do not establish independence from the original training dataset.")
        if y is None:
            warnings.append("No complete target columns supplied; generating predictions without accuracy/regression scoring.")
    encoded = _canonical(model)
    _require(len(encoded) <= 6_000_000, "Model artifact exceeds the 6 MB size limit")
    start = perf_counter()
    pred = _frozen(model, cfg, x[index])
    elapsed = (perf_counter() - start) * 1e3
    metrics = _scores(y[index] if y is not None else None, pred, cfg)
    result.update(metrics)
    if csi is not None:
        result.update(csi_scores(csi, dataset, cfg, index, y[index] if y is not None else None, pred, _number))
    result.update({"predicted_rows": len(index), "scored_rows": len(index) if y is not None else 0,
                   "inference_ms": elapsed, "inference_latency_ms_per_row": elapsed / len(index),
                   "model_bytes": len(encoded), "model_sha256": sha256(encoded).hexdigest()})
    rows = [{"row_index": int(i), "prediction": _plain(p, cfg["task"]),
             "actual": _plain(y[i], cfg["task"]) if y is not None else None} for i, p in zip(index, pred)]
    artifacts["model"] = model
    if beam is not None:
        artifacts["beam_controller"] = beam
    return {"action": action, "result": result, "rows": rows, "artifacts": artifacts, "warnings": warnings}

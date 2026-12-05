"""Reusable held-out CSI policy evaluator and migration of the five CSI projects.

The graph explicitly exposes raw CSI acquisition, causal window preprocessing,
predictor(s), and held-out RF policy comparison as separate executable nodes.
No evaluation node performs hidden data generation or model fitting.
"""
from copy import deepcopy

from app.studio_csi_forecast import score_csi_forecast
from app.studio_csi_window import window_csi_sequences
from app.studio_graph_ml import _one, _table, _artifact
from app.studio_predictor import _require

PORTS = {
    "csi-policy": ({"ml-in": "ml", "control-in": "control",
                    "control-baseline-in": "control", "sensor-in": "sensor"},
                   {"sensor-out": "sensor"}),
}
FAN_IN = set()
OPTIONAL_INPUTS = {("csi-policy", "control-baseline-in"), ("csi-policy", "sensor-in")}
HEAVY = set()


def csi_policy(node, inputs, ctx):
    prepared = _one(inputs, "ml-in", {"features"})
    dataset = _table(prepared.get("dataset"))
    learned = _one(inputs, "control-in", {"prediction"})
    baseline = (_one(inputs, "control-baseline-in", {"prediction"})
                if inputs.get("control-baseline-in") else None)
    raw = (_table(_one(inputs, "sensor-in", {"dataset"}))
           if inputs.get("sensor-in") else None)
    provenance = dataset.get("provenance", {})
    if raw is not None:
        params = provenance.get("parameters", {})
        _require(window_csi_sequences(raw, params.get("history"), params.get("horizon")) == dataset,
                 "Raw CSI input does not reproduce the exact wired preprocessed dataset")
    report = score_csi_forecast(
        dataset, learned, baseline=baseline, raw_dataset=raw,
        generated_warnings=provenance.get("warnings", []),
    )
    result = report["result"]
    return {"sensor-out": _artifact("research-result", report)}, {
        "policy": result["policy"], "nmse": result["nmse"],
        "persistence_nmse": result["persistence_nmse"],
        "mean_predicted_policy_snr_db": result["mean_predicted_policy_snr_db"],
        "mean_oracle_snr_db": result["mean_oracle_snr_db"],
        "temporal_leakage_free": result["temporal_leakage_free"],
        "oracle_bounded": result["oracle_bounded"], "warnings": report["warnings"],
    }


HANDLERS = {"csi-policy": csi_policy}


def _wire(a, b, source_handle, target_handle):
    return {"id": a["id"] + "-" + b["id"] + "-" + target_handle,
            "source": a["id"], "target": b["id"],
            "sourceHandle": source_handle, "targetHandle": target_handle}


def migrate(project, action):
    """Build editable staged CSI graph while preserving frozen source project."""
    _require(action == "csi-forecast", "Unsupported CSI migration action")
    p = deepcopy(project)
    nodes, edges = p["nodes"], p["edges"]
    generator = next(n for n in nodes if n["type"] == "dataset-generator")
    features = next(n for n in nodes if n["type"] == "features")
    predictor = next(n for n in nodes if n["type"] == "ml-predictor")
    result = next(n for n in nodes if n["type"] == "prediction-output")
    generator["params"]["output"] = "raw"
    features["params"].update(history=generator["params"]["history"],
                              horizon=generator["params"]["horizon"])
    predictor["params"]["mode"] = "train"
    result["type"] = "csi-policy"
    result["dx"] = max(result["dx"], predictor["dx"] + 300)
    edges.extend([
        _wire(generator, result, "sensor-out", "sensor-in"),
        _wire(features, result, "ml-out", "ml-in"),
    ])
    if generator["params"].get("sensorMode") == "lidar":
        # The existing LiDAR node specifies the temporal capture location,
        # not an independent measured detector. Its pose/range/scan settings
        # are consumed by the native trajectory generator.
        lidar = next(n for n in nodes if n["type"] == "lidar")
        generator["params"]["lidarId"] = lidar["id"]
        ablation = deepcopy(predictor)
        ablation.update(id="CSIOnly1", name="CSIOnly1", dy=predictor["dy"] + 170)
        ablation["params"]["features"] = ",".join(
            field for field in predictor["params"]["features"].split(",")
            if not field.startswith("lidar_")
        )
        nodes.append(ablation)
        edges.extend([
            _wire(features, ablation, "ml-out", "ml-in"),
            _wire(ablation, result, "control-out", "control-baseline-in"),
        ])
    return p, result["id"]

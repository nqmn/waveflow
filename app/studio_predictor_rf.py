"""Explicit bridge from a frozen Studio ML prediction to the native RF engine.

Only a wired AP -> RIS -> UE and a predicted absolute *azimuth in degrees*
are supported. This is an RF model comparison, not a hardware phase driver.
"""
from copy import deepcopy
import math

from app.validators import ValidationError


def evaluate_predicted_beam(data, nodes, edges, run_predictor, run_project):
    # First execute the real frozen graph; never train using the evaluation rows.
    prediction = run_predictor({**data, "action": "ml-predict"})
    bridge = prediction.get("artifacts", {}).get("beam_controller")
    if not bridge:
        raise ValidationError("Wire ML Predictor -> Beam controller -> RIS to evaluate a beam")
    if prediction["result"]["task"] != "regression":
        raise ValidationError("Beam evaluation requires a numeric regression target in azimuth degrees, not beam class IDs")
    target_names = prediction["result"]["targets"]
    target = bridge.get("target") or target_names[0]
    if target not in target_names:
        raise ValidationError("Beam controller target must match an ML regression target")
    row_index = bridge["predictionRow"]
    matches = [row for row in prediction["rows"] if row["row_index"] == row_index]
    if len(matches) != 1:
        raise ValidationError("Beam controller predictionRow is outside the attached dataset")
    value = matches[0]["prediction"]
    if isinstance(value, list):
        value = value[target_names.index(target)]
    try:
        angle = float(value)
    except (TypeError, ValueError):
        raise ValidationError("Predicted azimuth must be numeric degrees") from None
    if not math.isfinite(angle) or abs(angle) > 360:
        raise ValidationError("Predicted azimuth must be finite and within [-360, 360] degrees")
    angle = (angle + 180.0) % 360.0 - 180.0

    by_id = {node["id"]: node for node in nodes}
    ris = by_id.get(bridge["ris_id"])
    if ris is None or ris["type"] != "ris":
        raise ValidationError("Beam controller must be wired to a RIS")
    def valid_rf(e):
        return e.get("sourceHandle") == "rf-out" and e.get("targetHandle") == "rf-in"
    sources = [by_id[e["source"]] for e in edges if valid_rf(e) and e["target"] == ris["id"]
               and by_id[e["source"]]["type"] == "ap"]
    receivers = [by_id[e["target"]] for e in edges if valid_rf(e) and e["source"] == ris["id"]
                 and by_id[e["target"]]["type"] == "ue"]
    if len(sources) != 1 or len(receivers) != 1:
        raise ValidationError("Beam evaluation requires exactly one wired AP -> RIS -> UE RF path")
    ap, ue = sources[0], receivers[0]
    dx, dy = ue["x"] - ris["x"], ue["y"] - ris["y"]
    if math.hypot(dx, dy) <= 1e-12:
        raise ValidationError("RIS and UE must have distinct horizontal positions for azimuth evaluation")
    geometric = math.degrees(math.atan2(dy, dx))
    rf_ids = {ap["id"], ris["id"], ue["id"]}
    # Keep the exact physical scene (including walls); omit ML labels, models
    # and sensing nodes from native execution so truth doesn't feed inference.
    payload = {"action": "connect",
               "nodes": [deepcopy(node) for node in nodes if node["id"] in rf_ids or node["type"] == "wall"],
               "edges": [deepcopy(edge) for edge in edges if valid_rf(edge) and
                         edge["source"] in rf_ids and edge["target"] in rf_ids],
               "settings": deepcopy(data.get("settings", {})),
               "selection": {"ap": ap["id"], "ris": ris["id"], "ue": ue["id"]}}

    def native(azimuth):
        return run_project({**payload, "settings": {**payload["settings"], "beamAngle": azimuth}})

    evaluated, baseline = native(angle), native(geometric)
    rf_result, base_result = evaluated["result"], baseline["result"]
    snr, base_snr = rf_result.get("snr_dB"), base_result.get("snr_dB")
    regret = float(base_snr - snr) if snr is not None and base_snr is not None else None
    prediction["action"] = "ml-beam-evaluate"
    prediction["result"].update({
        "beam_row_index": row_index, "beam_target": target,
        "predicted_azimuth_deg": angle,
        "geometric_azimuth_deg": geometric,
        "circular_angle_error_deg": abs((angle - geometric + 180.0) % 360.0 - 180.0),
        "native_applied_angle_deg": rf_result.get("beam_angle"),
        "predicted_snr_dB": snr, "geometric_snr_dB": base_snr,
        "snr_regret_dB": regret,
        "predicted_power_dBm": rf_result.get("pwr_dBm"),
        "channel_model_used": rf_result.get("channel_model_used"),
        "baseline_channel_model_used": base_result.get("channel_model_used"),
        "channel_model_fallback_reason": rf_result.get("channel_model_fallback_reason"),
    })
    prediction["artifacts"]["rf_evaluation"] = {
        "selection": payload["selection"], "predicted": evaluated, "geometric_baseline": baseline,
        "angle_convention": "Absolute azimuth from RIS +X in degrees",
        "model_scope": "Native WaveFlow connect; may clip FOV, use fallback, or reorient panel.",
    }
    prediction["phases"] = evaluated.get("phases")
    prediction["selection"] = payload["selection"]
    prediction.setdefault("warnings", []).append(
        "Predicted azimuth is evaluated using the selected native RF model, with the same scene and seed as the geometric baseline. "
        "Native FOV clipping, automatic orientation and model fallbacks may apply; phase grid is a native preview, not proof of hardware execution."
    )
    return prediction

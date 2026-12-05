"""Reusable Studio graph adapters for the existing native RF engines.

Ports carry explicit wired route descriptions, never implicit free-space links
or fabricated measurements. Numerical RF evaluations delegate to the same
Studio/native implementations as the single-action UI and CLI.
"""
from copy import deepcopy
import math

from app.validators import ValidationError

_MAX_RF_PATHS = 16


def _artifact(kind, value):
    return {"kind": kind, "value": value}


def _one(node, inputs, port, kinds, optional=False):
    values = inputs.get(port, [])
    if optional and not values:
        return None
    if len(values) != 1:
        raise ValidationError(f"{node['name']}: connect exactly one {port} input")
    entry = values[0]
    if entry["kind"] not in kinds:
        raise ValidationError(
            f"{node['name']}: {port} expects {', '.join(sorted(kinds))}; "
            f"received {entry['kind']}"
        )
    return entry


def _node(ctx, ident):
    for n in ctx["nodes"]:
        if n["id"] == ident:
            return n
    raise ValidationError(f"Unknown RF graph node {ident}")


def _selected(node, ctx, kinds):
    from app.studio import _select
    selection = dict(ctx["selection"])
    result = {}
    for kind in kinds:
        requested = node["params"].get(kind)
        if requested:
            selection[kind] = requested
        name = _select(ctx["nodes"], selection, kind)
        result[kind] = next(n["id"] for n in ctx["nodes"] if n["name"] == name)
    return result


def _rf_edge(ctx, source, target):
    return [e for e in ctx["edges"] if e.get("source") == source
            and e.get("target") == target
            and e.get("sourceHandle", "rf-out") == "rf-out"
            and e.get("targetHandle", "rf-in") == "rf-in"]


def _route_payload(ctx, action, route, *, settings=None, selection=None, walls=True):
    """Subset raw graph to the precise route; include every physical wall."""
    edges = []
    for source, target in zip(route, route[1:]):
        matches = _rf_edge(ctx, source, target)
        if len(matches) != 1:
            raise ValidationError(f"RF route requires a unique wired link {source} -> {target}")
        edges.append(deepcopy(matches[0]))
    nodes = [deepcopy(_node(ctx, ident)) for ident in route]
    if walls:
        nodes.extend(deepcopy(n) for n in ctx["nodes"] if n["type"] == "wall")
    return {"action": action, "nodes": nodes, "edges": edges,
            "settings": deepcopy(ctx["settings"] if settings is None else settings),
            "selection": deepcopy(selection or {})}


def _absolute(value, field="Azimuth"):
    if isinstance(value, (bool, str)) or not isinstance(value, (float, int)):
        raise ValidationError(f"{field} must be numeric degrees")
    angle = float(value)
    if not math.isfinite(angle) or not -360 <= angle <= 360:
        raise ValidationError(f"{field} must be finite and within [-360, 360] degrees")
    return (angle + 180.0) % 360.0 - 180.0


def _source(node, inputs, ctx):
    from app.studio import _freq, _number
    p = node["params"]
    freq = _freq(p)
    power = _number(p, ["powerDbm", "power_dBm"], 20 if node["type"] == "ap" else -30, -100, 40)
    kind = "wireless-route" if node["type"] == "ap" else "cascade-route"
    return {"rf-out": _artifact(kind, {"route": [node["id"]], "frequency_GHz": freq,
                                      "source_power_dBm": power})}, {
        "frequency_GHz": freq, "source_power_dBm": power,
    }


def _ris(node, inputs, ctx):
    from app.studio import _freq, _number
    entry = _one(node, inputs, "rf-in", {"wireless-route"})
    route = entry["value"]
    if len(route["route"]) != 1 or _node(ctx, route["route"][0])["type"] != "ap":
        raise ValidationError(f"{node['name']}: only AP -> RIS -> UE native links are supported; "
                              "serial multi-RIS propagation is not implemented")
    freq = _freq(node["params"], route["frequency_GHz"])
    if not math.isclose(freq, route["frequency_GHz"], rel_tol=1e-9):
        raise ValidationError(f"{node['name']}: AP/RIS frequency mismatch")
    side = _number(node["params"], ["arraySize", "N"], 16, 2, 32, integer=True)
    bits = _number(node["params"], "bits", 2, 1, 4, integer=True)
    command = _one(node, inputs, "control-in", {"beam-command"}, optional=True)
    route = {**route, "route": [*route["route"], node["id"]]}
    if command:
        angle = _absolute(command["value"].get("azimuth_deg"))
        destination = command["value"].get("ris_id")
        if destination is not None and destination != node["id"]:
            raise ValidationError(f"{node['name']}: beam command targets another RIS")
        route["beam_angle_deg"] = angle
        # Do not let a native sweep/command silently target a different UE:
        # the UE validates the destination upon consumption.
        if command["value"].get("ue_id"):
            route["command_ue_id"] = command["value"]["ue_id"]
        if command["value"].get("fixed_panel"):
            route["fixed_panel"] = True
            route["elevation_deg"] = command["value"].get("elevation_deg", 0.0)
    return {"rf-out": _artifact("wireless-route", route)}, {
        "array_side": side, "phase_bits": bits, "frequency_GHz": freq,
        "commanded_azimuth_deg": route.get("beam_angle_deg"),
        "model": "Native link with automatic geometry or an absolute-azimuth steering command",
    }


def _fixed_diagnostics(payload, route, ue):
    """Reuse the independent fixed-panel far-field model (JRDB reference).

    Fixed diagnostics are kept separate from native link power and SNR: native
    link engines are not calibrated to this independently computed array factor.
    """
    import numpy as np
    from app.studio_jrdb import _setup_rf, _phase_command
    from app.studio import _number
    rf = _setup_rf(payload)
    az = math.radians(route["beam_angle_deg"])
    el = math.radians(_number(route, "elevation_deg", 0, -90, 90))
    # A direction vector is sufficient for far-field beam phase generation;
    # place the virtual command target beyond Fraunhofer for distance metadata.
    direction = np.array([math.cos(el)*math.cos(az), math.cos(el)*math.sin(az), math.sin(el)])
    distance = max(float(rf["fraunhofer_m"]), 1.0) * 2
    target = rf["origin"] + direction*distance
    truth = np.array([ue["x"], ue["y"], ue["z"]], dtype=float)
    diagnostic, phases = _phase_command(rf, target, truth)
    if not diagnostic.get("steering_allowed") or not diagnostic.get("truth_within_fov"):
        raise ValidationError("Fixed-panel command, AP or UE lies outside the configured front-facing RIS FOV")
    # The virtual command-point distance is not the UE distance.
    diagnostic.pop("estimated_distance_m", None)
    diagnostic.pop("far_field_distance_ok", None)
    diagnostic["actual_ue_distance_m"] = float(np.linalg.norm(truth-rf["origin"]))
    diagnostic["actual_far_field_distance_ok"] = bool(
        min(diagnostic["actual_ue_distance_m"], rf["ap_distance"]) >= rf["fraunhofer_m"])
    diagnostic["scope"] = "Ideal fixed-panel normalized far-field array factor, not link SNR/power"
    return {"result": diagnostic, "phases": phases}


def _ue(node, inputs, ctx):
    entries = inputs.get("rf-in", [])
    if not 1 <= len(entries) <= _MAX_RF_PATHS:
        raise ValidationError(f"{node['name']}: connect 1–{_MAX_RF_PATHS} candidate AP/RIS routes")
    links = []
    for entry in entries:
        if entry["kind"] != "wireless-route":
            raise ValidationError(f"{node['name']}: expects AP or RIS wireless route")
        route = entry["value"]
        path = [*route["route"], node["id"]]
        if len(path) not in (2, 3):
            raise ValidationError("Only direct AP -> UE and AP -> RIS -> UE routes are supported")
        if route.get("command_ue_id") not in (None, node["id"]):
            raise ValidationError(f"{node['name']}: beam command targets another UE")
        selection = {"ap": path[0], "ue": path[-1]}
        action = "direct"
        if len(path) == 3:
            action = "connect"
            selection["ris"] = path[1]
        settings = deepcopy(ctx["settings"])
        if "beam_angle_deg" in route:
            settings["beamAngle"] = route["beam_angle_deg"]
        # Preserve the project's native beamAngle setting when no explicit
        # command overrides it; the direct action does not consume this field.
        payload = _route_payload(ctx, action, path, settings=settings, selection=selection)
        fixed = _fixed_diagnostics(payload, route, node) if route.get("fixed_panel") else None
        response = ctx["run_project"](payload)
        metrics = response["result"]
        snr = metrics.get("snr_dB")
        if not isinstance(snr, (int, float)) or not math.isfinite(snr):
            raise ValidationError(f"{node['name']}: native link did not return a finite SNR")
        link = {"route": path, "action": action, "result": metrics,
                "phases": response.get("phases"), "warnings": response.get("warnings", [])}
        if fixed:
            link["fixed_panel_diagnostic"] = fixed
            link["warnings"] = [*link["warnings"],
                                "Native link result and independent fixed-panel diagnostic are different models."]
        links.append(link)
    # Native evaluation per candidate. Stable tie-break, no coherent power
    # summation or cross-route interference is implied.
    selected = max(links, key=lambda link: link["result"]["snr_dB"])
    value = {"links": links, "selected": selected, "policy": "highest native SNR; independent paths",
             "model_scope": "No coherent multi-link combining or simultaneous interference"}
    return {"sensor-out": _artifact("rf-metrics", value)}, {
        "candidate_count": len(links), "selected_route": selected["route"],
        "snr_dB": selected["result"]["snr_dB"],
        "pwr_dBm": selected["result"].get("pwr_dBm"),
        "policy": value["policy"], "channel_model_used": selected["result"].get("channel_model_used"),
    }


def _stage(node, inputs, ctx):
    from app.studio import _number
    entry = _one(node, inputs, "rf-in", {"cascade-route"})
    p = node["params"]
    if node["type"] == "amp":
        gain = _number(p, "gainDb", 15, -30, 50)
        nf = _number(p, "noiseFigureDb", 3, 0, 40)
    else:
        gain = -_number(p, "lossDb", 3, 0, 100) if "lossDb" in p else _number(p, "gainDb", -3, -100, 0)
        nf = _number(p, "noiseFigureDb", -gain, 0, 100)
    route = entry["value"]
    return {"rf-out": _artifact("cascade-route", {**route, "route": [*route["route"], node["id"]]})}, {
        "gain_dB": gain, "noise_figure_dB": nf,
        "model": "Ideal matched, frequency-independent two-port stage",
    }


def _receiver(node, inputs, ctx):
    entry = _one(node, inputs, "rf-in", {"cascade-route"})
    path = [*entry["value"]["route"], node["id"]]
    payload = _route_payload(ctx, "cascade", path, walls=False)
    result = ctx["run_project"](payload)["result"]
    return {"sensor-out": _artifact("rf-cascade", result)}, {
        "route": path, "gain_dB": result["gain_dB"], "pwr_dBm": result["pwr_dBm"],
        "noise_figure_dB": result["noise_figure_dB"], "model": result["model"],
    }


def _sweep(node, inputs, ctx):
    from app.studio import _number, _choice
    from controller.beamsweeping.common import clamp_local_deflection_to_ris_fov
    p = node["params"]
    selection = _selected(node, ctx, ("ap", "ris", "ue"))
    path = [selection[k] for k in ("ap", "ris", "ue")]
    settings = deepcopy(ctx["settings"])
    algo = _choice(p, "algorithm", settings.get("sweepAlgorithm", "coarse-fine"),
                   {"linear", "coarse-fine", "hierarchical", "de"})
    settings.update(sweepAlgorithm=algo, fov=_number(p, "fov", settings.get("fov", 60), 1, 90),
                    step=_number(p, "step", settings.get("step", 10), 1, 90))
    response = ctx["run_project"](_route_payload(ctx, "sweep", path, settings=settings, selection=selection))
    result = response["result"]
    snr = result.get("best_snr_dB")
    if snr is None or not math.isfinite(snr):
        raise ValidationError("Beam sweep returned no finite best SNR")
    local = result["best_angle_deg"]
    if algo == "de":
        azimuth = result["beam_angle_deg"]
    elif algo == "hierarchical":
        # Full native stage entries retain both angle conventions.
        candidates = [point for stage in ("stage1", "stage2", "stage3")
                      for point in result.get(stage, [])
                      if math.isclose(point["local_angle_deg"], local, abs_tol=1e-7)
                      and math.isclose(point["snr_db"], snr, abs_tol=1e-7)]
        if not candidates:
            raise ValidationError("Could not resolve the native hierarchical absolute beam angle")
        azimuth = candidates[0]["abs_angle_deg"]
    else:
        # Native linear/coarse-fine results expose local codebook angles;
        # map them back using their recorded incident reference and shared clamp.
        ap, ris, ue = [_node(ctx, ident) for ident in path]
        max_angle = _number(ris["params"], ["maxAngle", "max_angle_deg"], 90, 1, 90)
        delta = float(clamp_local_deflection_to_ris_fov([local], max_angle)[0])
        base = result["base_angle"] if algo == "linear" else result["specular_angle"]
        sign = 1
        if algo == "coarse-fine":
            direction = math.degrees(math.atan2(ue["y"]-ris["y"], ue["x"]-ris["x"]))
            diff = direction - base
            while diff > 180:
                diff -= 360
            while diff < -180:
                diff += 360
            sign = 1 if diff > 0 else -1
        azimuth = base + sign*delta
    # Native angles are at most ±540 in intermediate calculations, normalize
    # before constructing the bounded command.
    azimuth = _absolute(float((azimuth + 180) % 360 - 180))
    command = {"azimuth_deg": azimuth, "angle_reference": "absolute azimuth",
               "source": "native beam sweep", "ris_id": selection["ris"],
               "ue_id": selection["ue"],
               "native_result": result, "trace": response.get("trace", []),
               "warnings": [*response.get("warnings", []),
                            "Native sweep estimators use simulated target geometry; not a UE-blind search. "
                            "Subsequent Connect may use different orientation/model assumptions."]}
    return {"control-out": _artifact("beam-command", command)}, {
        "algorithm": algo, "azimuth_deg": azimuth, "native_best_snr_dB": snr,
        "native_angle_reference": result.get("angle_reference"),
        "channel_model_used": result.get("channel_model_used"),
    }


def _codebook(node, inputs, ctx):
    from app.studio import _number
    p = node["params"]
    start = _number(p, "startDeg", -90, -180, 180)
    stop = _number(p, "stopDeg", 90, -180, 180)
    step = _number(p, "stepDeg", 15, 0.5, 360)
    if stop < start:
        raise ValidationError("Codebook stopDeg must be >= startDeg")
    n = math.floor((stop-start)/step + 1e-9) + 1
    if n > 361:
        raise ValidationError("Codebook must contain <= 361 candidates")
    angles = list(dict.fromkeys(_absolute(start + i*step) for i in range(n)))
    return {"control-out": _artifact("angle-codebook", {
        "angles_deg": angles, "angle_reference": "absolute azimuth", "units": "deg",
    })}, {"angle_count": len(angles), "angle_reference": "absolute azimuth"}


def _prediction_angle(node, prediction):
    from app.studio import _number
    p = node["params"]
    result = prediction["result"]
    if result["task"] != "regression":
        raise ValidationError("Phase Controller requires regression azimuth, not a beam class ID")
    targets = result["targets"]
    target = p.get("target") or targets[0]
    if target not in targets or target == "best_angle":
        raise ValidationError("Select an explicit absolute-azimuth regression target, not local best_angle")
    row = _number(p, "predictionRow", 0, 0, 5000, integer=True)
    matches = [r for r in prediction["rows"] if r["row_index"] == row]
    if len(matches) != 1:
        raise ValidationError("Phase Controller predictionRow not in the prediction artifact")
    value = matches[0]["prediction"]
    if isinstance(value, list):
        value = value[targets.index(target)]
    return _absolute(value)


def _phase_controller(node, inputs, ctx):
    from app.studio import _choice, _number
    p = node["params"]
    mode = _choice(p, "mode", "azimuth", {"azimuth", "fixed-azimuth", "codebook", "input"})
    entry = _one(node, inputs, "control-in",
                 {"angle-codebook", "beam-command", "prediction"}, optional=True)
    if mode in {"azimuth", "fixed-azimuth"}:
        if entry:
            raise ValidationError("Explicit azimuth mode must not ignore a connected control input; use input or codebook mode")
        angle = _absolute(_number(p, "azimuthDeg", 0, -360, 360))
        value = {}
    elif mode == "codebook":
        if not entry or entry["kind"] != "angle-codebook":
            raise ValidationError("Codebook mode requires a connected angle codebook")
        angles = entry["value"]["angles_deg"]
        index = _number(p, "beamIndex", 0, 0, len(angles)-1, integer=True)
        angle = _absolute(angles[index])
        value = {"beam_index": index}
    else:
        if not entry:
            raise ValidationError("Input mode requires a prediction or beam command")
        if entry["kind"] == "beam-command":
            value = deepcopy(entry["value"])
            angle = _absolute(value.get("azimuth_deg"))
        elif entry["kind"] == "prediction":
            angle = _prediction_angle(node, entry["value"])
            value = {}
        else:
            raise ValidationError("Select codebook mode for an angle codebook")
    value.update(azimuth_deg=angle, angle_reference="absolute azimuth", source=node["id"])
    if mode == "fixed-azimuth":
        value.update(fixed_panel=True, elevation_deg=_number(p, "elevationDeg", 0, -90, 90))
    return {"control-out": _artifact("beam-command", value)}, {
        "mode": mode, "azimuth_deg": angle, "fixed_panel_diagnostic": bool(value.get("fixed_panel")),
    }


def _metrics(node, inputs, ctx):
    entries = inputs.get("sensor-in", [])
    if not entries:
        raise ValidationError("RF Metrics requires a connected measurement input")
    records = []
    for entry in entries:
        value = entry["value"]
        if entry["kind"] == "rf-metrics":
            records.extend({"route": " -> ".join(link["route"]), **link["result"]} for link in value["links"])
        elif entry["kind"] == "rf-cascade":
            records.append({"route": "cascade", **value})
        elif entry["kind"] == "waveform-result":
            records.append({"route": "waveform", **value["result"]})
        else:
            raise ValidationError("RF Metrics accepts wireless receiver, cascade or waveform measurements")
    # Only common finite scalar numeric metrics are admissible. Explicit units
    # are retained in the native field names; heterogeneous schemas cannot be
    # silently zero-filled or converted to fabricated values.
    def numbers(record):
        return {k for k, v in record.items() if isinstance(v, (float, int))
                and not isinstance(v, bool) and math.isfinite(v)}
    fields = sorted(set.intersection(*(numbers(record) for record in records)))
    requested = node["params"].get("columns", "")
    if requested:
        if not isinstance(requested, str):
            raise ValidationError("RF Metrics columns must be comma-separated names")
        selected = [name.strip() for name in requested.split(",")]
        if len(set(selected)) != len(selected) or any(name not in fields for name in selected):
            raise ValidationError("RF Metrics columns must be unique, finite numeric metrics common to every input")
        fields = selected
    if not fields:
        raise ValidationError("RF measurement inputs have no shared numeric metrics")
    # Respect the ML table cap (including identifier column).
    if len(fields) > 63:
        raise ValidationError("Select up to 63 RF metric columns")
    dataset = {"schema": "waveflow-ml-v1", "columns": ["route", *fields],
               "rows": [[record["route"], *[float(record[name]) for name in fields]] for record in records],
               "source_kind": "local", "provenance": {
                   "mode": "rf-metrics", "description": "Native simulated RF metrics; not independent measured observations",
               }}
    return {"sensor-out": _artifact("dataset", dataset)}, {
        "row_count": len(records), "column_count": len(dataset["columns"]),
        "columns": dataset["columns"], "source": "native simulated metrics",
    }


def _waveform(node, inputs, ctx):
    selection = _selected(node, ctx, ("ap", "ris", "ue"))
    path = [selection[k] for k in ("ap", "ris", "ue")]
    response = ctx["run_project"](_route_payload(ctx, "waveform", path, selection=selection))
    return {"sensor-out": _artifact("waveform-result", response)}, {
        "source": response["instruments"]["source"], "route": path,
        "warnings": response.get("warnings", []),
    }


def _path_selection(node, inputs, ctx):
    """Native geometry-only path estimator; not an RF power combiner."""
    from app.studio import _choice
    selection = _selected(node, ctx, ("ap", "ue"))
    settings = deepcopy(ctx["settings"])
    settings["pathAlgorithm"] = _choice(node["params"], "algorithm", settings.get("pathAlgorithm", "dijkstra"),
                                         {"dijkstra", "astar", "greedy", "exhaustive"})
    payload = {"action": "paths", "settings": settings, "selection": selection,
               "nodes": [deepcopy(n) for n in ctx["nodes"] if n["type"] in {"ap", "ris", "ue", "wall"}],
               "edges": []}
    response = ctx["run_project"](payload)
    value = {**response, "model_scope": "Native geometric path estimator; advisory, not wired-path execution"}
    return {"sensor-out": _artifact("path-result", value)}, {
        "algorithm": settings["pathAlgorithm"], "path_count": len(response["result"]["paths"]),
        "model_scope": value["model_scope"],
    }


HANDLERS = {
    "ap": _source, "ris": _ris, "ue": _ue,
    "rf-source": _source, "amp": _stage, "filter": _stage, "attenuator": _stage, "rf-receiver": _receiver,
    "beam-sweep": _sweep, "codebook": _codebook, "phase-controller": _phase_controller,
    "rf-metrics": _metrics, "waveform-analysis": _waveform, "path-selection": _path_selection,
}

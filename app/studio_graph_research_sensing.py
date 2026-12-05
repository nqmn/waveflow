"""Reusable staged LiDAR and synchronized ISAC research components.

The legacy references and graph components share the same scientific kernels.
The graph path uses actual upstream scene/model/trajectory/radar/point-cloud
artifacts and a connected RF route, and never dispatches a template action.
The evaluators are bounded temporal/held-out batches, not live feedback loops.
"""
from copy import deepcopy

import numpy as np

from app.validators import ValidationError
from app.studio_sensing import (
    _study_configuration, _study_first_cloud, _study_detector, _evaluate_sensing,
)
from app.studio_sigma2026 import (
    _C, _xyz, _trajectory, _wall_geometry, _lidar_observation,
    _radar_observation, _evaluate_sigma_isac,
)


_SOURCE = "lidar-study-source"
_DETECTOR = "lidar-study-detector"
_EVALUATOR = "lidar-study-evaluation"
_TRAJECTORY = "isac-trajectory"
_LIDAR = "isac-lidar-series"
_RADAR = "isac-radar-series"
_ISAC = "isac-codebook-evaluation"
_SENSOR_OUT = {"sensor-out": "sensor"}
_SENSOR_IN = {"sensor-in": "sensor"}
PORTS = {
    _SOURCE: ({}, dict(_SENSOR_OUT)),
    _DETECTOR: (dict(_SENSOR_IN), dict(_SENSOR_OUT)),
    _EVALUATOR: (dict(_SENSOR_IN), dict(_SENSOR_OUT)),
    _TRAJECTORY: ({}, dict(_SENSOR_OUT)),
    _LIDAR: (dict(_SENSOR_IN), dict(_SENSOR_OUT)),
    _RADAR: (dict(_SENSOR_IN), dict(_SENSOR_OUT)),
    _ISAC: (dict(_SENSOR_IN), dict(_SENSOR_OUT)),
}
FAN_IN = {(_EVALUATOR, "sensor-in"), (_ISAC, "sensor-in")}
OPTIONAL_INPUTS = set()
HEAVY = {_DETECTOR, _EVALUATOR, _ISAC}


def _emit(kind, value, summary):
    return {"sensor-out": {"kind": kind, "value": value}}, summary


def _consume(node, inputs, kinds):
    """Exactly one artifact of each requested kind, with no silent overwrite."""
    values = inputs.get("sensor-in", [])
    if len(values) != len(kinds) or {v["kind"] for v in values} != set(kinds):
        raise ValidationError(f"{node['name']} needs exactly one of each: {', '.join(kinds)}")
    return {v["kind"]: v["value"] for v in values}


def _node(ctx, ident, kind):
    matches = [n for n in ctx["nodes"] if n["type"] == kind and ident in (n["id"], n["name"])]
    if len(matches) != 1:
        raise ValidationError(f"Select one {kind} component")
    return matches[0]


def _target(node, ctx, kind):
    requested = node["params"].get("target")
    if not isinstance(requested, str) or not requested:
        raise ValidationError(f"Set {node['name']} target to a {kind} component ID or name")
    return _node(ctx, requested, kind)


def _route(ctx, metrics):
    """Use the RF route actually executed upstream, not canvas selection."""
    links = metrics.get("links", [])
    if len(links) != 1 or len(links[0].get("route", [])) != 3:
        raise ValidationError("Research evaluation requires one connected AP -> RIS -> UE route")
    path = links[0]["route"]
    roles = {kind: _node(ctx, ident, kind) for kind, ident in zip(("ap", "ris", "ue"), path)}
    return roles, path, links[0]["result"]["snr_dB"]


def _radio_project(ctx, path, extra=()):
    """Project only the connected radio endpoints and declared scene context."""
    identifiers = set(path)
    nodes = [deepcopy(n) for n in ctx["nodes"] if n["id"] in identifiers or n["type"] == "wall"]
    nodes.extend(deepcopy(n) for n in extra)
    edges = [deepcopy(e) for e in ctx["edges"] if
             (e["source"], e["target"]) in set(zip(path, path[1:])) and
             e["sourceHandle"] == "rf-out" and e["targetHandle"] == "rf-in"]
    if len(edges) != 2:
        raise ValidationError("Expected two connected RF hops")
    return {"nodes": nodes, "edges": edges, "settings": deepcopy(ctx["settings"]),
            "selection": dict(zip(("ap", "ris", "ue"), path))}


def _legacy_type(node, kind):
    return {**node, "type": kind}


def _settings_with(settings, node, keys):
    """Explicit local overrides; blank/missing values inherit project controls."""
    return {**settings, **{k: node["params"][k] for k in keys
                          if k in node["params"] and node["params"][k] != ""}}


def _lidar_source(node, inputs, ctx):
    human = _target(node, ctx, "human")
    config = _study_configuration(node, human, ctx["settings"])
    points = _study_first_cloud(config)
    return _emit("synthetic-lidar-study", {"sensor_id": node["id"], "human_id": human["id"],
                                         "configuration": config, "points_xyz_m": points},
                 {"point_count": len(points), "seed": config["seed"],
                  "scope": "Unlabelled synthetic first frame; generation geometry retained for independent scoring"})


def _detector(node, inputs, ctx):
    scene = _consume(node, inputs, ("synthetic-lidar-study",))["synthetic-lidar-study"]
    trained = _study_detector(scene["configuration"], scene["points_xyz_m"])
    return _emit("calibrated-lidar-study", {"scene": scene, "trained": trained},
                 trained["detection_metrics"])


def _sensing_evaluation(node, inputs, ctx):
    from app.studio import _choice, _number

    data = _consume(node, inputs, ("calibrated-lidar-study", "rf-metrics"))
    model = data["calibrated-lidar-study"]
    roles, path, snr = _route(ctx, data["rf-metrics"])
    scene = model["scene"]
    roles["lidar"] = _legacy_type(_node(ctx, scene["sensor_id"], _SOURCE), "lidar")
    roles["human"] = _node(ctx, scene["human_id"], "human")
    project = _radio_project(ctx, path, (roles["lidar"], roles["human"]))
    mode = _choice(node["params"], "mode", "lidar", {"lidar", "tracking", "ml-beam"})
    # Local evaluator controls override the project timeline without changing
    # independent detector calibration/training or mutating upstream evidence.
    config = {**scene["configuration"]}
    settings = _settings_with(ctx["settings"], node, ("frames", "frameInterval", "codebookStep"))
    config.update(frames=_number(settings, "frames", 12, 2, 32, integer=True),
                  interval=_number(settings, "frameInterval", .25, .1, 2.),
                  codebook_step=_number(settings, "codebookStep", 10., 5., 45.))
    # Native link calls use the wired radio endpoints; the static upstream
    # probe is not reused as a moving-target truth measurement.
    result = _evaluate_sensing(mode, project, ctx["run_project"], roles,
                               config, scene["points_xyz_m"],
                               model["trained"], wired=True)
    return _emit("research-result", result,
                 {"mode": mode, "input_route": path, "input_static_snr_dB": snr,
                  **result["result"], "warnings": result.get("warnings", [])})


def _isac_trajectory(node, inputs, ctx):
    target = _target(node, ctx, "ue")
    settings = _settings_with(ctx["settings"], node, ("frames", "frameInterval", "sigmaVelocityX", "sigmaVelocityY"))
    trajectory = _trajectory(_xyz(target), settings)
    trajectory["target_id"] = target["id"]
    return _emit("isac-trajectory", trajectory,
                 {"frames": trajectory["frames"], "frame_interval_s": trajectory["dt"],
                  "target_id": target["id"], "velocity_m_s": trajectory["velocity"]})


def _isac_lidar(node, inputs, ctx):
    from app.studio import _number

    trajectory = _consume(node, inputs, ("isac-trajectory",))["isac-trajectory"]
    sensor = _xyz(node)
    walls, _ = _wall_geometry(ctx["nodes"])
    max_range = _number(node["params"], "range", 35., .1, 300.)
    noise = _number(node["params"], "noiseStd", .035, 0., 2.)
    records = [_lidar_observation(i, np.asarray(position), np.asarray(trajectory["heading"]),
                                  sensor, walls, max_range, noise, trajectory["seed"])
               for i, position in enumerate(trajectory["positions"])]
    return _emit("isac-lidar-series", {"sensor_id": node["id"], "trajectory": trajectory,
                                     "clouds": records},
                 {"frames": trajectory["frames"], "detected_frames": sum(len(c) >= 8 for c in records),
                  "point_count": sum(len(c) for c in records),
                  "association": "known vehicle, visible cuboid; no clutter or measured scanner"})


def _isac_radar(node, inputs, ctx):
    from app.studio import _number

    trajectory = _consume(node, inputs, ("isac-trajectory",))["isac-trajectory"]
    radar = _xyz(node)
    walls, _ = _wall_geometry(ctx["nodes"])
    frequency = _number(node["params"], "freqGHz", 77., 1., 120.)
    max_range = _number(node["params"], "range", 60., .1, 300.)
    records = [_radar_observation(i, i * trajectory["dt"], np.asarray(position),
                                  np.asarray(trajectory["velocity"]), radar, walls,
                                  max_range, _C / (frequency * 1e9))
               for i, position in enumerate(trajectory["positions"])]
    return _emit("isac-radar-series", {"sensor_id": node["id"], "trajectory": trajectory,
                                     "radar": records},
                 {"frames": trajectory["frames"], "detected_frames": sum(r["detected"] for r in records),
                  "radar_frequency_GHz": frequency, "scope": "Ideal range/Doppler, not sampled IQ"})


def _isac_evaluate(node, inputs, ctx):
    data = _consume(node, inputs, ("isac-lidar-series", "isac-radar-series", "rf-metrics"))
    lidar, radar = data["isac-lidar-series"], data["isac-radar-series"]
    trajectory = lidar["trajectory"]
    _roles, path, snr = _route(ctx, data["rf-metrics"])
    if radar["trajectory"] != trajectory or trajectory["target_id"] != path[-1]:
        raise ValidationError("Both ISAC sensor series must share the connected UE trajectory")
    if len(lidar["clouds"]) != trajectory["frames"] or len(radar["radar"]) != trajectory["frames"]:
        raise ValidationError("Incomplete synchronized ISAC frame series")
    project = _radio_project(ctx, path,
                             (_legacy_type(_node(ctx, lidar["sensor_id"], _LIDAR), "lidar"),
                              _legacy_type(_node(ctx, radar["sensor_id"], _RADAR), "radar")))
    project["settings"] = _settings_with(project["settings"], node, ("sigmaCodebook", "sigmaAzFov", "sigmaElFov"))
    result = _evaluate_sigma_isac(project, synchronized={"trajectory": trajectory,
                                                         "clouds": lidar["clouds"],
                                                         "radar": radar["radar"]})
    return _emit("research-result", result,
                 {"input_route": path, "input_static_snr_dB": snr, **result["result"],
                  "warnings": result.get("warnings", [])})


HANDLERS = {
    _SOURCE: _lidar_source,
    _DETECTOR: _detector,
    _EVALUATOR: _sensing_evaluation,
    _TRAJECTORY: _isac_trajectory,
    _LIDAR: _isac_lidar,
    _RADAR: _isac_radar,
    _ISAC: _isac_evaluate,
}


def _edge(source, target, domain="sensor"):
    return {"id": f"{source}-{target}-{domain}", "source": source, "target": target,
            "sourceHandle": f"{domain}-out", "targetHandle": f"{domain}-in"}


def _block(ident, kind, dx, dy, params=None):
    return {"id": ident, "name": ident, "type": kind, "params": params or {},
            "x": 0, "y": 0, "z": 0, "dx": dx, "dy": dy}


def migrate(project, action):
    """Build an editable component graph from a frozen sensor-study project."""
    if action not in {"lidar", "tracking", "ml-beam", "sigma-isac"}:
        raise ValidationError("Unsupported sensor study migration")
    p = deepcopy(project)
    from app.studio import _select
    physical = {n["type"] for n in p["nodes"] if n["type"] in {"ap", "ris", "ue", "human", "lidar", "radar"}}

    def selected(kind):
        if kind not in physical:
            raise ValidationError(f"Missing {kind} component in sensor study")
        name = _select(p["nodes"], p.get("selection", {}), kind)
        return next(n for n in p["nodes"] if n["type"] == kind and n["name"] == name)

    ap, ris, ue, lidar = (selected(k) for k in ("ap", "ris", "ue", "lidar"))
    ids = [n["id"] for n in (ap, ris, ue)]
    edges = [_edge(ids[0], ids[1], "rf"), _edge(ids[1], ids[2], "rf")]
    nodes = [ap, ris, ue, *[n for n in p["nodes"] if n["type"] == "wall"]]
    if action == "sigma-isac":
        radar = selected("radar")
        lidar["type"] = _LIDAR
        radar["type"] = _RADAR
        trajectory = _block("TRAJ1", _TRAJECTORY, 30, 260, {"target": ue["id"]})
        lidar.update(dx=285, dy=260)
        radar.update(dx=285, dy=400)
        result = _block("ISACEVAL1", _ISAC, 760, 260)
        nodes += [trajectory, lidar, radar, result]
        edges += [_edge(trajectory["id"], n["id"]) for n in (lidar, radar)]
        edges += [_edge(n["id"], result["id"]) for n in (lidar, radar, ue)]
    else:
        human = selected("human")
        lidar["type"] = _SOURCE
        lidar["params"]["target"] = human["id"]
        detector = _block("DET1", _DETECTOR, 275, 285)
        result = _block("SENSEEVAL1", _EVALUATOR, 760, 285, {"mode": action})
        nodes += [human, lidar, detector, result]
        edges += [_edge(lidar["id"], detector["id"]), _edge(detector["id"], result["id"]),
                  _edge(ue["id"], result["id"])]
    p.update(nodes=nodes, edges=edges)
    return p, result["id"]

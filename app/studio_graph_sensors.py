"""Bounded observation sources for the Studio component graph.

LiDAR reuses the synthetic point-cloud generators from ``studio_sensing``;
finite-height opaque visibility follows the same helper used by the local
SiGMA example. Radar is an ideal monostatic kinematic model and the camera
is a geometric bearing/pinhole projection, not a radar ADC or RGB renderer.
These sources are stateless and reproducibly seeded. No simulator truth,
labels, remote filesystem paths, or credentials enter the output artifacts.
"""
from hashlib import sha256
import json
import math
import re

import numpy as np

from app.validators import ValidationError
from app.studio_sensing import _human_points, _rng, _scene
from app.studio_sigma2026 import _clear

_REPLAY_SCHEMA = "waveflow-sensor-replay-v1"
_MAX_REPLAY_CHARS = 250_000
_MAX_POINTS = 1500
_SPEED_OF_LIGHT = 299792458.0


def _position(node):
    return np.array([node[k] for k in ("x", "y", "z")], dtype=float)


def _number(params, key, default, low, high, integer=False):
    # One familiar Studio parameter validation policy (including numeric-string
    # property values), imported lazily to avoid an adapter/dispatcher cycle.
    from app.studio import _number as checked_number
    return checked_number(params, key, default, low, high, integer=integer)


def _choice(params, key, default, options):
    value = params.get(key, default)
    if not isinstance(value, str) or value not in options:
        raise ValidationError(f"{key} must be one of {', '.join(options)}")
    return value


def _source_inputs(inputs):
    if any(inputs.values()):
        raise ValidationError("Sensor and environment components do not accept wire inputs")


def _target(node, ctx):
    """Resolve known scene geometry for generation, never for the ML output."""
    requested = node["params"].get("target", "")
    if not isinstance(requested, str):
        raise ValidationError("Sensor target must be a human/UE ID or name, or 'none'")
    if requested == "none":
        return None
    targets = [n for n in ctx["nodes"] if n["type"] in {"human", "ue"}]

    def named(request, candidates):
        matches = [n for n in candidates if request in (n["id"], n["name"])]
        if len(matches) != 1:
            raise ValidationError("Sensor target must resolve to one human or UE")
        return matches[0]

    if requested:
        return named(requested, targets)
    # Prefer the human actor when present; a multi-UE scenario may instead
    # provide the existing Canvas UE selection, or an explicit sensor target.
    humans = [n for n in targets if n["type"] == "human"]
    candidates = humans or targets
    if not candidates:
        return None
    kind = candidates[0]["type"]
    selected = ctx["selection"].get(kind)
    if selected:
        return named(selected, candidates)
    if len(candidates) == 1:
        return candidates[0]
    raise ValidationError("Set the sensor target explicitly when several candidate targets exist")


def _target_point(target):
    point = _position(target)
    if target["type"] == "human":
        point[2] += _number(target["params"], "height", 1.7, 1.0, 2.5) / 2
    return point


def _wall_geometry(node):
    p = node["params"]
    start = _position(node)
    end = np.array([_number(p, ["endX", "x2"], start[0] + 2, -1e4, 1e4),
                    _number(p, ["endY", "y2"], start[1], -1e4, 1e4)])
    if np.linalg.norm(start[:2] - end) < 1e-8:
        raise ValidationError(f"Wall {node['name']} must have nonzero length")
    height = _number(p, ["height", "heightM"], 8.0, 0.01, 100.0)
    return start[:2], end, float(start[2]), float(start[2] + height)


def _walls(ctx):
    return [_wall_geometry(n) for n in ctx["nodes"] if n["type"] == "wall"]


def _sensor_setup(node, ctx):
    p = node["params"]
    prefix = p.get("featurePrefix", "") or node["type"]
    if not isinstance(prefix, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", prefix):
        raise ValidationError("featurePrefix must be a letter followed by at most 31 letters, digits or underscores")
    mode = _choice(p, "mode", "synthetic", ("synthetic", "replay"))
    seed = _number(p, "seed", ctx["settings"].get("seed", 42), 0, 2**32 - 1, integer=True)
    stream = int.from_bytes(sha256(node["id"].encode("utf-8")).digest()[:4], "little")
    return prefix, mode, seed, _rng(seed, 505, stream)


def _replay(node):
    """Parse a small explicitly pasted local frame; never open a file/URL."""
    raw = node["params"].get("replayJson")
    if not isinstance(raw, str) or not 1 <= len(raw) <= _MAX_REPLAY_CHARS:
        raise ValidationError(f"Replay JSON must contain 1–{_MAX_REPLAY_CHARS} characters")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValidationError("Invalid sensor replay JSON") from exc
    if (not isinstance(payload, dict) or payload.get("schema") != _REPLAY_SCHEMA
            or payload.get("sensor_type") != node["type"] or not isinstance(payload.get("record"), dict)
            or set(payload) - {"schema", "sensor_type", "record", "source"}):
        raise ValidationError(f"Replay requires {_REPLAY_SCHEMA}, matching sensor_type and record object")
    source = payload.get("source", "local JSON frame")
    if not isinstance(source, str) or not 1 <= len(source) <= 256:
        raise ValidationError("Replay source must be a nonempty string of at most 256 characters")
    return payload["record"], source


def _replay_value(record, name, lower, upper):
    value = record.get(name)
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not lower <= value <= upper or not math.isfinite(value)):
        raise ValidationError(f"Replay {name} must be finite numeric in [{lower}, {upper}]")
    return float(value)


def _detected(record, fields):
    detected = record.get("detected")
    expected = {"detected", *fields} if detected is True else {"detected"}
    if not isinstance(detected, bool) or set(record) != expected:
        raise ValidationError("Replay must include boolean detected and observation fields only when detected")
    return detected


def _replay_points(record):
    raw = record.get("points_xyz_m")
    if set(record) != {"points_xyz_m"} or not isinstance(raw, list) or len(raw) > _MAX_POINTS:
        raise ValidationError(f"LiDAR replay requires only points_xyz_m (0–{_MAX_POINTS} XYZ triplets)")
    for row in raw:
        if not isinstance(row, list) or len(row) != 3:
            raise ValidationError("LiDAR replay points must be XYZ triplets")
        for value in row:
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not -1e4 <= value <= 1e4 or not math.isfinite(value)):
                raise ValidationError("LiDAR replay coordinates must be finite numbers within ±10000 m")
    return np.asarray(raw, dtype=float).reshape(-1, 3)


def _observations(node, prefix, features, raw, provenance):
    # No target center, labels, or ground-truth association is copied into
    # learned inputs. Values represent observed coordinates or kinematic data.
    values = {prefix + "_" + key: float(value) for key, value in features.items()}
    artifact = {"sensor_type": node["type"], "feature_prefix": prefix, "features": values, "raw": raw,
                "provenance": provenance}
    return {"sensor-out": {"kind": "observations", "value": artifact}}, {
        "sensor_type": node["type"], **values, "provenance": provenance}


def human(node, inputs, ctx):
    _source_inputs(inputs)
    p = node["params"]
    return {}, {"role": "environment actor (not a sensed observation)",
                "height_m": _number(p, "height", 1.7, 1.0, 2.5),
                "position_xyz_m": _position(node).tolist()}


def wall(node, inputs, ctx):
    _source_inputs(inputs)
    start, end, low, high = _wall_geometry(node)
    loss = _number(node["params"], ["attenuationDb", "attenuation_dB"], 20, 0, 120)
    return {}, {"role": "environment obstacle (not a signal source)",
                "start_xyz_m": [*start.tolist(), low], "end_xyz_m": [*end.tolist(), low],
                "height_m": high - low, "rf_attenuation_db": loss,
                "sensor_scope": "opaque finite-height plane in synthetic sensor visibility"}


def lidar(node, inputs, ctx):
    _source_inputs(inputs)
    p = node["params"]
    prefix, mode, seed, rng = _sensor_setup(node, ctx)
    sensor = _position(node)
    ground = _number(p, "groundZ", 0.0, -100.0, 100.0)
    max_range = _number(p, "range", 20.0, 2.0, 80.0)
    noise = _number(p, "noiseStd", 0.025, 0.0, 0.25)
    scan_rate = _number(p, "scanRate", 10.0, 0.1, 240.0)
    association = _choice(p, "association", "unassociated", ("unassociated", "known-target"))
    if mode == "replay":
        record, source = _replay(node)
        points = _replay_points(record)
        if np.any(np.linalg.norm(points - sensor, axis=1) > max_range + 1e-8):
            raise ValidationError("LiDAR replay contains points beyond its configured range")
        if association != "unassociated":
            raise ValidationError("LiDAR replay is unassociated; target identity is not authenticated")
        provenance = {"mode": mode, "association": association, "source": source,
                      "scope": "user-provided XYZ frame; origin/calibration not authenticated; no truth labels"}
    else:
        target = _target(node, ctx)
        center = None
        height = 1.7
        if target is not None:
            center = _position(target)
            if target["type"] == "human":
                height = _number(target["params"], "height", 1.7, 1.0, 2.5)
            else:
                # A UE is only a point; this mode supplies a human-sized
                # geometric proxy to exercise a point-cloud pipeline.
                center[2] = ground
        if association == "unassociated":
            points, _unused_truth = _scene(sensor, center, ground, height, max_range, noise, rng)
        else:
            points = (_human_points(center, height, rng) if center is not None else np.empty((0, 3)))
            points += rng.normal(0.0, noise, points.shape)
            points = points[np.linalg.norm(points - sensor, axis=1) <= max_range]
        walls = _walls(ctx)
        if walls:
            points = np.asarray([point for point in points if _clear(sensor, point, walls)],
                                dtype=float).reshape(-1, 3)
        provenance = {"mode": mode, "association": association, "seed": seed,
                      "scope": "idealized XYZ proxy points and optional opaque walls; not physical ray tracing or measured LiDAR",
                      "centroid_scope": "all returns (not a human estimate)" if association == "unassociated"
                      else "target-only simulated returns; assumes prior target association"}
    features = {"point_count": len(points)}
    if len(points):
        ranges = np.linalg.norm(points - sensor, axis=1)
        features.update(range_min_m=np.min(ranges), range_median_m=np.median(ranges),
                        range_max_m=np.max(ranges))
        features.update({f"centroid_{axis}_m": value for axis, value in zip("xyz", np.mean(points, axis=0))})
    return _observations(node, prefix, features, {
        "points_xyz_m": points.tolist(), "sensor_xyz_m": sensor.tolist(), "ground_z_m": ground,
        "max_range_m": max_range, "noise_std_m": noise, "seed": seed,
        "nominal_scan_rate_hz": scan_rate}, provenance)


def radar(node, inputs, ctx):
    _source_inputs(inputs)
    p = node["params"]
    prefix, mode, seed, rng = _sensor_setup(node, ctx)
    max_range = _number(p, "range", 30.0, 0.1, 300.0)
    freq = _number(p, "freqGHz", 77.0, 1.0, 120.0)
    range_std = _number(p, "rangeStd", 0.0, 0.0, 5.0)
    velocity_std = _number(p, "radialVelocityStd", 0.0, 0.0, 5.0)
    sensor = _position(node)
    observation = {}
    if mode == "replay":
        record, source = _replay(node)
        detected = _detected(record, ("range_m", "radial_velocity_m_s"))
        if detected:
            observation.update(range_m=_replay_value(record, "range_m", 0, max_range),
                               radial_velocity_m_s=_replay_value(record, "radial_velocity_m_s", -150, 150))
        provenance = {"mode": mode, "association": "user-declared", "source": source,
                      "scope": "user-provided kinematic observation; Doppler derived, source not authenticated"}
    else:
        target = _target(node, ctx)
        detected = False
        if target is not None:
            point = _target_point(target)
            delta = point - sensor
            distance = float(np.linalg.norm(delta))
            detected = 1e-8 < distance <= max_range and _clear(sensor, point, _walls(ctx))
            if detected:
                velocity = np.array([
                    _number(p, f"targetVelocity{axis.upper()}", target["params"].get(f"velocity{axis.upper()}", 0.0), -100, 100)
                    for axis in "xyz"])
                radial = float(velocity @ (delta / distance))
                observation.update(range_m=float(np.clip(distance + rng.normal(0, range_std), 0, max_range)),
                                   radial_velocity_m_s=radial + rng.normal(0, velocity_std))
        provenance = {"mode": mode, "association": "known-target", "seed": seed,
                      "scope": "ideal monostatic range/radial velocity plus optional noise and opaque-plane visibility; no FMCW IQ, clutter, or target detection"}
    if detected:
        # Approaching targets have negative radial velocity, hence positive
        # monostatic Doppler. This is derived, even for replay observations.
        observation["doppler_Hz"] = -2 * observation["radial_velocity_m_s"] * freq * 1e9 / _SPEED_OF_LIGHT
    return _observations(node, prefix, {"detected": int(detected), **observation}, {
        "detected": bool(detected), **observation, "sensor_xyz_m": sensor.tolist(), "frequency_GHz": freq}, provenance)


def _project_direction(azimuth_deg, elevation_deg, yaw_deg, pitch_deg, hfov, vfov):
    """Project a unit bearing into a pinhole camera (u right, v up)."""
    az, el, yaw, pitch = np.radians([azimuth_deg, elevation_deg, yaw_deg, pitch_deg])
    observed = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
    forward = np.array([np.cos(pitch) * np.cos(yaw), np.cos(pitch) * np.sin(yaw), np.sin(pitch)])
    right = np.array([np.sin(yaw), -np.cos(yaw), 0.0])
    up = np.cross(right, forward)
    depth = float(observed @ forward)
    if depth <= 1e-12:
        return None
    u = float(observed @ right / (depth * math.tan(math.radians(hfov / 2))))
    v = float(observed @ up / (depth * math.tan(math.radians(vfov / 2))))
    if abs(u) > 1 + 1e-10 or abs(v) > 1 + 1e-10:
        return None
    return float(np.clip(u, -1, 1)), float(np.clip(v, -1, 1))


def camera(node, inputs, ctx):
    _source_inputs(inputs)
    p = node["params"]
    prefix, mode, seed, rng = _sensor_setup(node, ctx)
    sensor = _position(node)
    max_range = _number(p, "range", 30.0, 0.1, 300.0)
    yaw = _number(p, "yawDeg", 0.0, -360.0, 360.0)
    pitch = _number(p, "pitchDeg", 0.0, -89.0, 89.0)
    hfov = _number(p, "horizontalFovDeg", 90.0, 1.0, 179.0)
    vfov = _number(p, "verticalFovDeg", 60.0, 1.0, 179.0)
    noise = _number(p, "bearingStdDeg", 0.0, 0.0, 20.0)
    fps = _number(p, "fps", 30.0, 0.1, 240.0)
    observation = {}
    if mode == "replay":
        record, source = _replay(node)
        detected = _detected(record, ("azimuth_deg", "elevation_deg"))
        if detected:
            az = _replay_value(record, "azimuth_deg", -180, 180)
            el = _replay_value(record, "elevation_deg", -90, 90)
            projected = _project_direction(az, el, yaw, pitch, hfov, vfov)
            if projected is None:
                raise ValidationError("Replay camera bearing lies outside the configured FOV")
            observation.update(azimuth_deg=az, elevation_deg=el, u_norm=projected[0], v_norm=projected[1])
        provenance = {"mode": mode, "association": "user-declared", "source": source,
                      "scope": "user-provided world-frame bearing; normalized coordinates derived, source not authenticated"}
    else:
        target = _target(node, ctx)
        detected = False
        if target is not None:
            point = _target_point(target)
            delta = point - sensor
            distance = float(np.linalg.norm(delta))
            if 1e-8 < distance <= max_range and _clear(sensor, point, _walls(ctx)):
                true_az = math.degrees(math.atan2(delta[1], delta[0]))
                true_el = math.degrees(math.atan2(delta[2], math.hypot(delta[0], delta[1])))
                # First enforce physical FOV on the geometric target, then on
                # the noisy bearing in the same configured pinhole projection.
                if _project_direction(true_az, true_el, yaw, pitch, hfov, vfov) is not None:
                    az = (true_az + rng.normal(0, noise) + 180) % 360 - 180
                    el = float(np.clip(true_el + rng.normal(0, noise), -90, 90))
                    projected = _project_direction(az, el, yaw, pitch, hfov, vfov)
                    if projected is not None:
                        detected = True
                        observation.update(azimuth_deg=az, elevation_deg=el,
                                           u_norm=projected[0], v_norm=projected[1])
        provenance = {"mode": mode, "association": "known-target", "seed": seed,
                      "scope": "known-associated geometric bearing and pinhole projection only; no RGB frames, image inference, or depth measurement"}
    return _observations(node, prefix, {"detected": int(detected), **observation}, {
        "detected": bool(detected), **observation, "sensor_xyz_m": sensor.tolist(),
        "yaw_deg": yaw, "pitch_deg": pitch, "nominal_fps": fps}, provenance)


HANDLERS = {"human": human, "wall": wall, "lidar": lidar, "radar": radar, "camera": camera}

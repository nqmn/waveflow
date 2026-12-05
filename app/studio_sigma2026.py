"""Illustrative SiGMA (Bian et al., 2026) synchronized ISAC reference.

Source: arXiv:2611.20665v1, Sections II–III and IV-C/D, Eqs. (4)–(5).
This is a local Cartesian site with editable line-segment buildings/walls,
single-vehicle motion, idealized LiDAR returns and monostatic radar kinematics.
It is NOT CARLA, Sionna RT, a geographical reconstruction, FMCW IQ synthesis,
camera inference, or a replay of the paper's data or trained predictor.
"""
import math

import numpy as np

from app.validators import ValidationError
from risnet.arrays.quantization import quantize_uniform_phases


_C = 299792458.0
_SOURCE = {
    "title": "SiGMA: Site-Grounded Multi-Modal ISAC Data Generation for Environment-Aware Communications",
    "author": "Yijie Bian, Wei Guo, Kai Zhang, Xiao Ye, Shurui Xu, Shenghui Song, Jun Zhang, Khaled B. Letaief",
    "year": 2026,
    "identifier": "arXiv:2611.20665v1",
    "url": "https://arxiv.org/abs/2611.20665",
    "code_url": "https://github.com/Trans-cending/SiGMA",
    "code_config_url": "https://github.com/Trans-cending/SiGMA/blob/main/configs/ris.yaml",
    "code_readme_sha": "5d5a5327c8212fde5129220195470f1284049495",
    "sections": "Sections II–III; Section IV-C, Eq. (4); Section IV-D, Eq. (5) and Fig. 7",
}


def _xyz(node):
    return np.array([node[k] for k in ("x", "y", "z")], dtype=float)


def _unit(delta):
    distance = float(np.linalg.norm(delta))
    if distance < 0.1:
        raise ValidationError("SiGMA radio/sensor nodes and vehicle must remain at least 0.1 m apart")
    return delta / distance, distance


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _wall_intersection(start, end, wall):
    """3-D finite-height wall; includes grazing and collinear intersections.

    A wall is an opaque vertical rectangular plane between its two endpoints.
    Segment endpoints are included. No transmission, diffraction or reflection
    from the wall is represented.
    """
    a, b, low, high = wall
    direction = end[:2] - start[:2]
    wall_vector = b - a
    relative = a - start[:2]
    det = _cross(direction, wall_vector)
    if abs(det) < 1e-10:
        # Parallel collinear paths: identify overlapping parameter interval.
        if abs(_cross(relative, wall_vector)) > 1e-10:
            return False
        denom = float(direction @ direction)
        if denom < 1e-16:
            w = float((start[:2] - a) @ wall_vector / (wall_vector @ wall_vector))
            if not 0 <= w <= 1:
                return False
            lo, hi = 0.0, 1.0
        else:
            t0 = float((a - start[:2]) @ direction / denom)
            t1 = float((b - start[:2]) @ direction / denom)
            lo, hi = max(0., min(t0, t1)), min(1., max(t0, t1))
            if hi < lo:
                return False
        z0, z1 = start[2] + np.array([lo, hi]) * (end[2] - start[2])
        return max(z0, z1) >= low and min(z0, z1) <= high
    t = _cross(relative, wall_vector) / det
    u = _cross(relative, direction) / det
    z = start[2] + t * (end[2] - start[2])
    return 0 <= t <= 1 and 0 <= u <= 1 and low <= z <= high


def _clear(start, end, walls):
    return not any(_wall_intersection(start, end, wall) for wall in walls)


def _angular_grid(normal, tangent, side, az_half, el_half):
    """Cartesian directions of a rectangular angular field of view."""
    az, el = np.meshgrid(np.linspace(-az_half, az_half, side),
                         np.linspace(-el_half, el_half, side))
    az, el = az.ravel(), el.ravel()
    azr, elr = np.radians(az), np.radians(el)
    vectors = (np.cos(elr) * np.cos(azr))[:, None] * normal
    vectors += (np.cos(elr) * np.sin(azr))[:, None] * tangent
    vectors[:, 2] = np.sin(elr)
    return vectors, az, el


def _vertical_panel(side, pitch, tangent):
    offsets = (np.arange(side) - (side - 1) / 2) * pitch
    horizontal, vertical = np.meshgrid(offsets, offsets)
    xyz = horizontal.ravel()[:, None] * tangent
    xyz[:, 2] = vertical.ravel()
    return xyz


def _tx_factor(direction, beam):
    """16-element half-wave ULA steered towards a fixed RIS direction.

    Array is transverse to the horizontal projection of the incident beam,
    and is modelled using unit-norm Tx weights (sqrt(16) matched field).
    """
    tangent = np.array([-beam[1], beam[0], 0.])
    if np.linalg.norm(tangent) < 1e-8:
        raise ValidationError("SiGMA AP and RIS must have distinct horizontal positions")
    tangent /= np.linalg.norm(tangent)
    offsets = np.arange(16) - 7.5
    return np.sum(np.exp(1j * np.pi * offsets * ((direction - beam) @ tangent))) / 4


def _point_cloud(sensor, target, heading, walls, max_range, noise, rng, visible):
    """Sample visible cuboid surface points, not a physical laser scanner.

    The sole vehicle has known approximate height/width. Occluded points and
    out-of-range points are discarded. No target IDs or true center are used
    by the centroid estimator after generation. This assumes prior vehicle
    association and no clutter, not real-world detection.
    """
    if not visible or np.linalg.norm(target - sensor) > max_range:
        return np.empty((0, 3))
    # Vehicle proxy centered at the receiver position; dimensions assumed.
    half = np.array([2.0, 0.9, 0.75])
    rotation = np.array([[heading[0], -heading[1], 0],
                         [heading[1], heading[0], 0], [0, 0, 1]])
    local_sensor = rotation.T @ (sensor - target)
    points = []
    for axis in range(3):
        # Surface normal must face the sensor.
        sign = np.sign(local_sensor[axis])
        if abs(local_sensor[axis]) <= half[axis]:
            continue
        face = rng.uniform(-half, half, size=(64, 3))
        face[:, axis] = half[axis] * sign
        points.extend(face @ rotation.T + target)
    points = np.asarray([p for p in points
                         if np.linalg.norm(p - sensor) <= max_range and _clear(sensor, p, walls)])
    if not len(points):
        return np.empty((0, 3))
    return points + rng.normal(0, noise, points.shape)


def _rank(observations, ris, directions):
    """Geometric prior from observed point centroid only; no oracle/ML."""
    if len(observations) < 8:
        return np.empty(0, dtype=int), None
    estimate = np.mean(observations, axis=0)
    delta = estimate - ris
    if np.linalg.norm(delta) < 0.1:
        return np.empty(0, dtype=int), None
    projected = delta / np.linalg.norm(delta)
    ranking = np.argsort(-(directions @ projected), kind="stable")
    return ranking, estimate


def _db(power):
    return float(10 * np.log10(power)) if power > 0 else None


def _pose(value):
    return {k: float(v) for k, v in zip(("x", "y", "z"), value)}


def _trajectory(initial, settings):
    """One explicit timestamped actor trajectory, shared by sensor/RF stages."""
    from app.studio import _number

    frames = _number(settings, "frames", 24, 2, 48, integer=True)
    dt = _number(settings, "frameInterval", .25, .01, 2.)
    velocity = np.array([_number(settings, "sigmaVelocityX", 1.4, -15., 15.),
                         _number(settings, "sigmaVelocityY", 0., -15., 15.), 0.])
    speed = np.linalg.norm(velocity)
    heading = velocity[:2] / speed if speed > 0 else np.array([1., 0.])
    seed = _number(settings, "seed", 42, 0, 2**32 - 1, integer=True)
    return {"frames": frames, "dt": dt, "velocity": velocity.tolist(),
            "heading": heading.tolist(), "seed": seed,
            "positions": [(initial + i*dt*velocity).tolist() for i in range(frames)]}


def _wall_geometry(nodes):
    from app.studio import _number

    walls = []
    wall_artifacts = []
    for node in nodes:
        if node["type"] != "wall":
            continue
        p = node["params"]
        start = _xyz(node)
        end = np.array([_number(p, ["endX", "x2"], start[0] + 2, -1e4, 1e4),
                        _number(p, ["endY", "y2"], start[1], -1e4, 1e4)])
        if np.linalg.norm(start[:2] - end) < 1e-8:
            raise ValidationError("SiGMA wall must have nonzero length")
        height = _number(p, ["height", "heightM"], 8, .01, 100.)
        walls.append((start[:2], end, start[2], start[2] + height))
        wall_artifacts.append({"name": node["name"], "start": _pose(start),
                               "end": _pose(np.r_[end, start[2]]), "height_m": height})
    return walls, wall_artifacts


def _lidar_observation(i, target, heading, sensor, walls, max_range, noise, seed):
    """Prior-associated, unlabelled visible cuboid point measurements."""
    return _point_cloud(sensor, target, heading, walls, max_range, noise,
                        np.random.default_rng(np.random.SeedSequence([seed, i])),
                        _clear(sensor, target, walls))


def _radar_observation(i, time_s, target, velocity, radar, walls, radar_range, radar_wavelength):
    """Ideal monostatic radar return, with positive Doppler toward the sensor."""
    radar_direction, radar_distance = _unit(target - radar)
    radar_visible = _clear(radar, target, walls) and radar_distance <= radar_range
    radial_velocity = float(velocity @ radar_direction)
    radar_doppler = -2 * radial_velocity / radar_wavelength
    return {"site_id": "illustrative-local-site", "trajectory_id": 1,
            "frame_id": f"frame-{i:03d}", "time_s": time_s, "detected": bool(radar_visible),
            "range_m": radar_distance if radar_visible else None,
            "radial_velocity_m_s": radial_velocity if radar_visible else None,
            "doppler_Hz": float(radar_doppler) if radar_visible else None}


def _evaluate_sigma_isac(data, *, synchronized=None):
    """Compute synchronized local-site frames and source-derived labels.

    Analytical two-hop narrowband scalar component channels are kept separate
    from the direct contribution. A fixed Tx beam and panel orientation are
    used for the entire trajectory. Metrics are illustrative, never a
    comparison against a matched paper dataset.
    """
    from app.studio import _freq, _number, _project, _select, _json_safe

    nodes, _, settings, selection = _project(data)
    names = {kind: _select(nodes, selection, kind) for kind in ("ap", "ris", "ue")}
    selected = {kind: next(n for n in nodes if n["name"] == name)
                for kind, name in names.items()}
    ap, ris, ue = (selected[k] for k in ("ap", "ris", "ue"))
    ap_xyz, ris_xyz, initial = map(_xyz, (ap, ris, ue))
    freq = _freq(ris["params"], _freq(ap["params"], 60.0))
    if not math.isclose(_freq(ap["params"], freq), freq, rel_tol=1e-9):
        raise ValidationError("AP and RIS frequencies must match")
    wavelength = _C / (freq * 1e9)
    wave_number = 2 * np.pi / wavelength
    side = _number(ris["params"], ["arraySize", "N"], 32, 2, 32, integer=True)
    bits = _number(ris["params"], "bits", 2, 1, 4, integer=True)
    reflection = _number(ris["params"], "sigmaReflectionAmplitude", 0.8, 0., 1.)
    codebook_count = _number(settings, "sigmaCodebook", 256, 256, 1024, integer=True)
    if codebook_count not in (256, 1024):
        raise ValidationError("sigmaCodebook must be 256 or 1024")
    az_half = _number(settings, "sigmaAzFov", 45., 1., 80.)
    el_half = _number(settings, "sigmaElFov", 20., 1., 80.)
    trajectory = _trajectory(initial, settings) if synchronized is None else synchronized["trajectory"]
    frames, dt, seed = trajectory["frames"], trajectory["dt"], trajectory["seed"]
    velocity, heading = np.asarray(trajectory["velocity"]), np.asarray(trajectory["heading"])
    if synchronized is not None and not np.array_equal(trajectory["positions"][0], initial):
        raise ValidationError("Connected SiGMA trajectory starts at a different UE position")
    angle = np.radians(_number(ris["params"], ["normalAngle", "normal_angle_deg"], 180, -360, 360))
    normal = np.array([np.cos(angle), np.sin(angle), 0.])
    tangent = np.array([-np.sin(angle), np.cos(angle), 0.])
    elements = _vertical_panel(side, wavelength / 2, tangent)
    walls, wall_artifacts = _wall_geometry(nodes)
    sensor_node = next((n for n in nodes if n["type"] == "lidar"), None)
    lidar = _xyz(sensor_node) if sensor_node else ris_xyz.copy()
    lidar_params = sensor_node["params"] if sensor_node else {}
    lidar_range = _number(lidar_params, "range", 35., .1, 300.)
    lidar_noise = _number(lidar_params, "noiseStd", .035, 0., 2.)
    radar_node = next((n for n in nodes if n["type"] == "radar"), None)
    radar = _xyz(radar_node) if radar_node else ris_xyz.copy()
    radar_params = radar_node["params"] if radar_node else {}
    radar_freq = _number(radar_params, "freqGHz", 77., 1., 120.)
    radar_range = _number(radar_params, "range", 60., .1, 300.)
    radar_wavelength = _C / (radar_freq * 1e9)
    beam, d_sr = _unit(ris_xyz - ap_xyz)
    incident = -beam  # panel -> AP, direction used in plane-wave approximation
    if incident @ normal <= 0:
        raise ValidationError("SiGMA AP must illuminate the front of the fixed RIS panel")
    directions, az, el = _angular_grid(normal, tangent, math.isqrt(codebook_count), az_half, el_half)
    ideal = -wave_number * ((directions + incident) @ elements.T)
    quantized, phase_states = quantize_uniform_phases(ideal, bits)
    configurations = np.exp(1j * quantized)
    sr_visible = _clear(ap_xyz, ris_xyz, walls)
    # H_SR f_RSU represented by the single projected per-element component.
    # At matched direction, unit-norm Tx beam has amplitude sqrt(16).
    h_sr = (wavelength / (4*np.pi*d_sr) * 4 *
            np.exp(-1j * wave_number * d_sr + 1j * wave_number * (elements @ incident)))
    if not sr_visible:
        h_sr *= 0
    samples = []
    cloud_preview = []
    rows, trace, artifacts_frames = [], [], []
    errors, align_errors, coherence_errors, normalized_bound_error = [], [], [], []
    oracle_errors = []
    ng_samples = {k: [] for k in (1, 5, 20, codebook_count)}
    top5 = []
    representative = None
    for i in range(frames):
        time_s = i * dt
        target = np.asarray(trajectory["positions"][i], dtype=float)
        departure, d_ru = _unit(target - ris_xyz)
        direct_dir, d_direct = _unit(target - ap_xyz)
        los_ru = _clear(ris_xyz, target, walls) and departure @ normal > 0
        los_direct = _clear(ap_xyz, target, walls)
        h_ru = (reflection * wavelength / (4*np.pi*d_ru) *
                np.exp(-1j * wave_number * d_ru + 1j * wave_number * (elements @ departure)))
        if not los_ru:
            h_ru *= 0
        component = h_sr * h_ru
        # Eq. (4) with H_SR f_RSU and h_RU^H represented as explicit
        # scalar forward-link complex gains (no second conjugation).
        cascade = np.einsum("qn,n->q", configurations, component, optimize=False)
        direct = (wavelength / (4*np.pi*d_direct) *
                  np.exp(-1j * wave_number * d_direct) *
                  _tx_factor(direct_dir, beam)) if los_direct else 0j
        total = cascade + direct
        powers = np.abs(cascade)**2
        effective_powers = np.abs(total)**2
        best_power = float(powers.max())
        best = int(np.argmax(powers)) if best_power > 0 else None
        effective_best = int(np.argmax(effective_powers)) if effective_powers.max() > 0 else None
        # Independent explicit scalar sum, independently sorted optimum, and
        # quadratic complex-sum identity including direct/RIS interference.
        if best is not None:
            independent = sum(complex(c) * complex(w) for c, w in zip(component, configurations[best]))
            errors.append(abs(cascade[best] - independent) / max(abs(independent), 1e-30))
            oracle_power = np.abs(np.sum(configurations * component[None, :], axis=1))**2
            oracle_errors.append(abs(float(oracle_power.max()) - float(oracle_power[best])) / best_power)
            align_errors.append(abs(abs(sum(abs(c) for c in component))**2 -
                                    abs(np.sum(np.exp(-1j*np.angle(component))*component))**2)
                                / max(sum(abs(c) for c in component)**2, 1e-30))
            normalized_bound_error.append(max(0., float(powers.max() - np.sum(np.abs(component))**2)) / best_power)
        algebraic = powers + abs(direct)**2 + 2*np.real(cascade*np.conj(direct))
        coherence_errors.append(float(np.max(np.abs(effective_powers - algebraic))) /
                                max(float(effective_powers.max()), 1e-30))
        if synchronized is None:
            cloud = _lidar_observation(i, target, heading, lidar, walls, lidar_range, lidar_noise, seed)
            radar_record = _radar_observation(i, time_s, target, velocity, radar, walls,
                                              radar_range, radar_wavelength)
        else:
            cloud = np.asarray(synchronized["clouds"][i], dtype=float).reshape(-1, 3)
            radar_record = synchronized["radar"][i]
        ranking, estimate = _rank(cloud, ris_xyz, directions)
        frame_id = f"frame-{i:03d}"
        if radar_record["frame_id"] != frame_id or radar_record["time_s"] != time_s:
            raise ValidationError("SiGMA radar and LiDAR frame alignment mismatch")
        gains = {}
        for k in ng_samples:
            if best is not None:
                recovered = float(powers[ranking[:k]].max() / best_power) if len(ranking) else 0.0
                gains[k] = recovered
                ng_samples[k].append(recovered)
            else:
                gains[k] = None
        hit = bool(best in ranking[:5]) if best is not None else None
        if hit is not None:
            top5.append(hit)
        row = {
            "site_id": "illustrative-local-site", "trajectory_id": 1,
            "frame_id": frame_id, "time_s": time_s,
            "target_x_m": float(target[0]), "target_y_m": float(target[1]), "target_z_m": float(target[2]),
            "direct_visibility": "LOS" if los_direct else "NLOS (opaque)",
            "ris_visible": bool(sr_visible and los_ru),
            "lidar_points": len(cloud), "radar_range_m": radar_record["range_m"],
            "doppler_Hz": radar_record["doppler_Hz"],
            "label": best, "selected_beam": int(ranking[0]) if len(ranking) else None,
            "top5_hit": hit, "ng_at_1": gains[1], "ng_at_5": gains[5], "ng_at_20": gains[20],
            "ris_best_gain_dB": _db(best_power), "direct_gain_dB": _db(abs(direct)**2),
            "effective_best_gain_dB": _db(float(effective_powers.max())),
            "effective_best_beam": effective_best,
        }
        rows.append(row)
        samples.append(radar_record)
        trace.append({"x": time_s, "y": gains[5], "kind": "NG@5 (geometric LiDAR prior, RIS-only)",
                      "ng_at_1": gains[1], "ng_at_5": gains[5], "ng_at_20": gains[20],
                      "direct_available": int(los_direct), "ris_available": int(best is not None)})
        cloud_payload = [dict(_pose(p), frame_id=frame_id, time_s=time_s, label="detected") for p in cloud]
        # Export complete per-frame observations and codebook powers, plus one
        # representative per-element complex channel for independent replay.
        frame_artifact = {
            "site_id": "illustrative-local-site", "trajectory_id": 1,
            "frame_id": frame_id, "time_s": time_s,
            "actor": {"position": _pose(target), "velocity_m_s": _pose(velocity)},
            "position_record": {"frame_id": frame_id, "time_s": time_s, "position": _pose(target)},
            "lidar": {"frame_id": frame_id, "time_s": time_s, "points": cloud_payload,
                      "centroid_estimate": _pose(estimate) if estimate is not None else None},
            "radar": radar_record,
            "channel": {"frame_id": frame_id, "time_s": time_s, "ap_ris_los": bool(sr_visible),
                        "ris_ue_front_los": bool(los_ru), "direct_los": bool(los_direct),
                        "direct_complex": direct, "ris_only_gain_linear": powers.tolist(),
                        "effective_gain_linear": effective_powers.tolist(), "ris_only_label": best,
                        "effective_label": effective_best},
            "ranked_candidates": ranking.tolist(),
            "ng": {str(k): gains[k] for k in gains},
        }
        for modality in ("position_record", "lidar", "channel"):
            frame_artifact[modality].update(site_id="illustrative-local-site", trajectory_id=1)
        artifacts_frames.append(frame_artifact)
        if (representative is None or
                (representative["channel"]["ris_only_label"] is None and best is not None) or
                (representative["channel"]["direct_los"] and not los_direct and best is not None)):
            representative = frame_artifact
            representative["channel"]["h_sr_times_fixed_tx"] = h_sr.copy()
            representative["channel"]["h_ru_hermitian_forward"] = h_ru.copy()
            representative["channel"]["ris_complex"] = cascade.copy()
            representative["channel"]["effective_complex"] = total.copy()
            cloud_preview = cloud_payload
    context_ng = {256: .84, 1024: .78}[codebook_count]
    context_accuracy = {256: .8163, 1024: .7351}[codebook_count]
    count_los = sum(r["direct_visibility"] == "LOS" for r in rows)
    result = {
        "model": "Local-site synchronized scalar LOS components + RIS codebook; geometric LiDAR prior",
        "dataset_kind": "illustrative synthetic local site, not paper dataset",
        "source_benchmark_comparable": False,
        "frequency_GHz": freq, "radar_frequency_GHz": radar_freq,
        "array_side": side, "physical_elements": side*side, "bits": bits,
        "reflection_amplitude": reflection,
        "transmit_antennas": 16, "receive_antennas": 1,
        "codebook_size": codebook_count, "candidate_angular_side": math.isqrt(codebook_count),
        "frame_count": frames, "direct_los_frames": count_los, "direct_nlos_frames": frames-count_los,
        "ris_available_frames": sum(r["label"] is not None for r in rows),
        "lidar_detected_frames": sum(r["lidar_points"] >= 8 for r in rows),
        "radar_detected_frames": sum(r["detected"] for r in samples),
        "ng_evaluable_frames": len(top5),
        "ng_at_1": float(np.mean(ng_samples[1])) if ng_samples[1] else None,
        "ng_at_5": float(np.mean(ng_samples[5])) if ng_samples[5] else None,
        "ng_at_20": float(np.mean(ng_samples[20])) if ng_samples[20] else None,
        "ng_all_ranked": float(np.mean(ng_samples[codebook_count])) if ng_samples[codebook_count] else None,
        "top5_accuracy": float(np.mean(top5)) if top5 else None,
        "paper_ng_at_5_context": context_ng, "paper_top5_accuracy_context": context_accuracy,
        "paper_codebook_size_context": codebook_count, "source_config_frequency_GHz": 60.0,
        "source_config_reflection_amplitude": 0.8,
        "paper_ng_at_20_context": .92, "paper_frames": 2616, "paper_trajectories": 50,
        "max_component_sum_relative_error": max(errors, default=0.),
        "max_coherent_power_relative_error": max(coherence_errors, default=0.),
        "max_label_oracle_relative_error": max(oracle_errors, default=0.),
        "max_matched_phase_relative_error": max(align_errors, default=0.),
        "max_normalized_bound_violation": max(normalized_bound_error, default=0.),
        "synchronized_frames": all(all(f[key] == f[k][key] for key in
                                           ("site_id", "trajectory_id", "frame_id", "time_s"))
                                   for f in artifacts_frames for k in ("position_record", "lidar", "radar", "channel")),
        "ng_monotone": all(r["ng_at_1"] is None or r["ng_at_1"] <= r["ng_at_5"] + 1e-12 <= r["ng_at_20"] + 2e-12
                           for r in rows),
        "representative_frame": representative["frame_id"],
    }
    label = representative["channel"]["ris_only_label"]
    phases = None if label is None else {"ris_name": ris["name"], "grid_size": side, "bits": bits,
        "phase_grid": {"ideal_deg": np.mod(np.degrees(ideal[label]), 360).reshape(side, side),
                       "quantized_deg": np.mod(np.degrees(quantized[label]), 360).reshape(side, side),
                       "phase_states": phase_states[label].reshape(side, side)}}
    artifacts = {
        "site": {"id": "illustrative-local-site", "coordinate_system": "Cartesian metres, synthetic; not georeferenced",
                 "ap": _pose(ap_xyz), "ris": _pose(ris_xyz), "panel_normal": _pose(normal),
                 "tx_fixed_direction": _pose(beam), "lidar": _pose(lidar), "radar": _pose(radar),
                 "walls": wall_artifacts},
        "codebook": {"size": codebook_count, "azimuth_half_fov_deg": az_half, "elevation_half_fov_deg": el_half,
                     "candidates": [{"index": q, "azimuth_deg": float(a), "elevation_deg": float(e)}
                                    for q, (a, e) in enumerate(zip(az, el))],
                     "panel_offsets_m": elements,
                     "representative_phase_states": phase_states[label] if label is not None else None,
                     "reflection_amplitude": reflection,
                     "representative_label": label},
        "frames": artifacts_frames,
    }
    warnings = [
        "Original local Cartesian scene only; no OSM/Overture reconstruction, CARLA, Sionna ray tracing, camera images or paper dataset import. Public upstream README/config were reviewed; no generated dataset or redistribution grant for all map assets was verified.",
        "Single-vehicle prior association; visible cuboid points and geometric centroid ranking, not camera/ML inference. Radar is analytic monostatic range and Doppler, not sampled FMCW IQ.",
        "RF assumes narrowband far-field isotropic scalar free-space hops, fixed 16-element unit-norm ULA beam, single Rx, half-wave square RIS pitch, quantized phase and configurable reflection amplitude applied to the forward RIS-to-UE component, and no ground bounce, diffraction, scattering, multipath, hardware or polarization. Blocked direct contribution is zero. Walls use opaque finite-height blockage; only the first LiDAR/radar node is used.",
        "The paper's NG@k uses RIS-only label powers (Eq. 4–5); coherent direct-plus-RIS powers are exported separately. Zero-power RIS frames are excluded from NG/Top5 denominator; failed association gives zero recovered power on evaluable frames. IDs are zero-based.",
        "The reported paper results are contextual only: different scenes, true camera predictor, trajectory splits and channel data. No reproduction claim or pass/fail comparison against these aggregates.",
        "Upstream RIS config specifies 60 GHz, 0.8 reflection amplitude and half-wave pitch; 28 GHz refers to its Town03 deployment, not this RIS case. Local dimensions, FOV, phase bits, heights, velocity and sensor kinematics are assumptions. Upstream RIS camera case disables radar; our LiDAR/radar are separate illustrative synchronized modalities, not source measurements.",
    ]
    diagonal = math.sqrt(2) * (side - 1) * wavelength / 2
    if min(d_sr, *[np.linalg.norm(np.asarray(target)-ris_xyz) for target in trajectory["positions"]]) < 2*diagonal**2/wavelength:
        warnings.append("One or more RIS hops are inside the conservative Fraunhofer distance; far-field gains are illustrative.")
    return _json_safe({"action": "sigma-isac", "result": result, "rows": rows, "trace": trace,
                       "point_cloud": cloud_preview, "radar": samples, "phases": phases,
                       "artifacts": artifacts, "selection": names,
                       "source": dict(_SOURCE), "warnings": warnings})



def run_sigma_isac(data):
    """Legacy entrypoint, using the same channel and observation kernels."""
    return _evaluate_sigma_isac(data)

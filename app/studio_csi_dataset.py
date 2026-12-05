"""Canvas-driven, reduced time-varying complex CSI experiment.

Use native deterministic SimRIS LoS path magnitudes, steering vectors and
scenario conventions. The native reference has fixed seeded *initial* phases;
the wrapper explicitly adds the carrier phase due to range change. Optional
Rician residuals use persistent plane waves (one draw per trajectory and hop)
instead of independent random channel realizations at every frame.

This is a narrowband, SISO, forced-LoS experiment with a reduced scattering
model, not full spatially consistent SimRIS/3GPP or calibrated LiDAR.
"""
from copy import deepcopy
from time import perf_counter
import math

import numpy as np

from app.studio_canvas_dataset import _choice, _candidates, _select, _position, _param, _make_scene, _fingerprint
from app.studio_predictor import DATASET_SCHEMA, MAX_COLUMNS, MAX_FEATURES, MAX_TARGETS, MAX_ROWS, _number, _require
from app.studio_csi_window import window_csi_sequences, _fingerprint as _table_fingerprint
from app.validators import ValidationError
from risnet.channels.simris import evaluate_simris_los_reference
from utils.lightris import lightris_wall_losses

C = 3e8  # Match the native SimRIS wavelength convention.
CSI_SCALE = 1e6
MAX_FRAMES = 200
MAX_TRAJECTORIES = 12
MAX_CALLS = 1600
MAX_RIS_SIDE = 16
RAYS = 16
FREQ_ALIASES = ("freqGHz", "frequencyGHz", "frequency_GHz")


def _config(nodes, settings):
    generators = [n for n in nodes if n["type"] == "dataset-generator"]
    _require(len(generators) == 1, "Project needs exactly one Dataset Generator")
    p = generators[0]["params"]
    _require(settings.get("engine") == "simris",
             "CSI Time Series requires the SimRIS engine in canvas settings")

    def get(key, default, low, high, integer=False):
        return _number(p.get(key, default), key, low, high, integer=integer)

    def flag(key, default):
        value = p.get(key, default)
        _require(isinstance(value, bool), f"{key} must be a boolean")
        return value

    cfg = {
        "mode": "csi-time-series",
        "engine": "simris",
        "environment": _choice(settings, "environment", "indoor", {"indoor", "outdoor"}),
        "scenario": _number(settings.get("scenario", 1), "scenario", 1, 2, integer=True),
        "samples": get("samples", 64, 8, MAX_FRAMES, True),
        "trajectoryCount": get("trajectoryCount", 6, 1, MAX_TRAJECTORIES, True),
        "seed": get("seed", 42, 0, 2**32 - 1, True),
        "dtMs": get("dtMs", 2, .1, 100),
        "speedMps": get("speedMps", 1, 0, 50),
        "headingDeg": get("headingDeg", 0, -360, 360),
        "positionJitterM": get("positionJitterM", .4, 0, 10),
        "headingJitterDeg": get("headingJitterDeg", 30, 0, 180),
        "history": get("history", 4, 1, 8, True),
        "horizon": get("horizon", 2, 1, 32, True),
        "panelMode": _choice(p, "panelMode", "selected", {"selected", "parallel"}),
        "targetSource": _choice(p, "targetSource", "ue", {"ue", "human"}),
        "sensorMode": _choice(p, "sensorMode", "none", {"none", "lidar"}),
        "profile": _choice(p, "profile", "effective", {"effective", "groups"}),
        "groupCount": get("groupCount", 2, 2, 3, True),
        "includeDirect": flag("includeDirect", True),
        "channelModel": _choice(p, "channelModel", "rician", {"los", "rician"}),
        "kFactorDb": get("kFactorDb", 20, 0, 40),
    }
    _require(cfg["samples"] >= cfg["history"] + cfg["horizon"],
             "Frames per trajectory must be at least history + horizon")
    # The mode intentionally holds power, frequency and obstacles constant.
    # The canvas parameter defaults remain compatible when switching modes.
    for key in ("frequencyMode", "powerMode", "wallMotion"):
        _require(p.get(key, "fixed") == "fixed", f"CSI Time Series requires fixed {key}")
    return cfg, p


def _int_param(params, aliases, default, low, high):
    value = next((params[name] for name in aliases if name in params), default)
    return _number(value, aliases[0], low, high, integer=True)


def _radio_config(ap, ue, panels, nodes, cfg):
    freq = _param(ap["params"], FREQ_ALIASES, 5.8, .01, 300)
    _require(freq in (28, 73), "CSI Time Series requires a 28 or 73 GHz AP (SimRIS benchmark bands)")
    first_ap = next(n for n in nodes if n["type"] == "ap")
    first_freq = _param(first_ap["params"], FREQ_ALIASES, 5.8, .01, 300)
    candidates = []
    for i, panel in enumerate(panels):
        f = _param(panel["params"], FREQ_ALIASES, first_freq, .01, 300)
        _require(math.isclose(f, freq, rel_tol=1e-9),
                 f"RIS {panel['name']} frequency must match the AP")
        side = _int_param(panel["params"], ("arraySize", "N"), 16, 2, MAX_RIS_SIDE)
        bits = _int_param(panel["params"], ("bits",), 2, 1, 4)
        candidates.append({"index": i, "id": panel["id"], "name": panel["name"],
                           "ris_side": side, "phase_bits": bits})
    wavelength = C / (freq * 1e9)
    max_doppler = cfg["speedMps"] / wavelength
    dt = cfg["dtMs"] / 1000
    # The centre-range and diffuse terms have at most speed/λ Doppler.
    # A tighter array-steering bound is checked against each full path below.
    _require(2 * max_doppler * dt < 1,
             f"Doppler aliasing: speed × sample interval must be less than λ/2 "
             f"({wavelength/2:.6g} m); decrease dtMs or speedMps")
    power = _param(ap["params"], ("powerDbm", "power_dBm"), 20, -100, 40)
    bw = _param(ap["params"], ("bandwidthMHz", "bandwidth_MHz"), 20, .1, 1000)
    ap_gain = _param(ap["params"], ("antennaGainDb", "antenna_gain_dBi"), 3, -30, 50)
    ue_gain = _param(ue["params"], ("antennaGainDb", "antenna_gain_dBi"), 3, -30, 50)
    nf = _param(ue["params"], ("noiseFigureDb", "noise_figure_dB"), 6, 0, 40)
    return candidates, wavelength, {
        "frequency_ghz": freq, "tx_power_dbm": power, "bandwidth_mhz": bw,
        "ap_gain_db": ap_gain, "ue_gain_db": ue_gain, "noise_figure_db": nf,
        "noise_power_dbm": -174 + 10 * math.log10(bw * 1e6) + nf,
        "max_doppler_hz": max_doppler,
    }


def _rng(seed, trajectory, role, panel=0):
    return np.random.default_rng(np.random.SeedSequence([seed, trajectory, role, panel]))


def _range_phase(d, d0, wavelength):
    """Carrier phase offset relative to the initial native LoS phase."""
    return np.exp(-2j * np.pi * (d - d0) / wavelength)


class _PlaneWaveResidual:
    """A reduced, spatially consistent residual; no frame-wise random draws.

    The RIS-side directions and mobile-side azimuths are frozen per ray. A
    half-wavelength planar steering vector across the RIS is used for every
    ray, and the evolving mobile phase is a plane-wave spatial projection.
    A fixed link evaluates at zero displacement. With independent uniformly
    phased rays, expected residual power per coefficient is one.
    """

    def __init__(self, rng, side, wavelength):
        az = rng.uniform(-np.pi, np.pi, RAYS)
        self.mobile_directions = np.column_stack((np.cos(az), np.sin(az)))
        if side:
            # Match native SimRIS's row-major planar element ordering.
            x, y = np.indices((side, side))
            grid = np.column_stack((x.ravel(), y.ravel()))
            ris_az = rng.uniform(-np.pi, np.pi, RAYS)
            ris_radius = np.sqrt(rng.uniform(0, 1, RAYS))
            ris_dir = ris_radius[:, None] * np.column_stack((np.cos(ris_az), np.sin(ris_az)))
            steering = np.exp(1j * np.pi * grid @ ris_dir.T)
        else:
            steering = np.ones((1, RAYS), dtype=complex)
        self.basis = steering * np.exp(1j * rng.uniform(-np.pi, np.pi, RAYS)) / math.sqrt(RAYS)
        self.wave_number = 2 * np.pi / wavelength

    def at(self, displacement):
        phase = np.exp(-1j * self.wave_number * (self.mobile_directions @ displacement[:2]))
        return np.sum(self.basis * phase[None, :], axis=1)


def _rician(los, residual, k_linear):
    # Magnitudes are native path/element gains, not normalized after seeing
    # a simulated or test trajectory. K is per-hop expected specular/diffuse
    # power ratio. Cascaded channel need not itself be Rician.
    return (math.sqrt(k_linear / (1 + k_linear)) * los
            + math.sqrt(1 / (1 + k_linear)) * np.abs(los) * residual)


def _distance(a, b):
    return float(np.linalg.norm(a - b))


def _segment_distance(point, start, end):
    """Minimum distance on the full continuous path, not just samples."""
    travel = end - start
    length2 = float(travel @ travel)
    fraction = float(np.clip((point - start) @ travel / length2, 0, 1)) if length2 else 0.
    return _distance(point, start + fraction * travel)


def _trajectory_doppler_bound(tx, ris_positions, candidates, origin, end, wavelength, cfg):
    """Conservative phase-rate bound accounting for native array steering.

    The mobile centre-range contributes at most v/λ Hz. The SimRIS
    element steering phase is a half-wavelength array position dot product
    with a direction projection; its derivative adds at most
    v/λ * aperture_radius/minimum_RIS_range. This bound includes between-
    sample closest approaches and protects the narrowband phase sampling.
    """
    base_doppler = cfg["speedMps"] / wavelength
    bound = base_doppler
    d_direct = _segment_distance(tx, origin, end)
    for ris, candidate in zip(ris_positions, candidates):
        side = candidate["ris_side"]
        min_range = _segment_distance(ris, origin, end)
        floor = max(.01, side * side * wavelength / 2)
        _require(min(_distance(tx, ris), min_range, d_direct) >= floor,
                 "CSI trajectory violates SimRIS far-field separation; move endpoints farther apart or reduce RIS size")
        aperture_radius = math.sqrt(2.) * (side - 1) * wavelength / 2
        bound = max(bound, base_doppler * (1 + aperture_radius / min_range))
    _require(2 * bound * cfg["dtMs"] / 1000 < 1,
             "Doppler aliasing: conservative moving array-steering phase bound exceeds Nyquist; decrease dtMs or speedMps")
    return bound


def _native_frame(tx, ris, rx, origin, side, wavelength, cfg, radio, residuals, displacement,
                  shared_direct, *, reflected_loss_db=0.0, direct_loss_db=0.0):
    # Use the same far-field lower bound as SimRIS's published preflight.
    # The native preflight's absolute x=0 and absolute height rules are paper
    # scene conventions; do not claim to match those geometries arbitrarily.
    d_h, d_g, d_d = _distance(tx, ris), _distance(ris, rx), _distance(tx, rx)
    floor = max(.01, side * side * wavelength / 2)
    _require(min(d_h, d_g, d_d) >= floor,
             "CSI geometry violates SimRIS far-field separation; move endpoints farther apart or reduce RIS size")
    try:
        native = evaluate_simris_los_reference(
            tx, ris, rx, ris_side=side, frequency_GHz=radio["frequency_ghz"],
            environment=cfg["environment"], scenario=cfg["scenario"],
            tx_antennas=1, rx_antennas=1, include_direct_path=cfg["includeDirect"],
            validate_preflight=False,
        )
    except (ValueError, ZeroDivisionError, FloatingPointError) as exc:
        raise ValidationError(f"Native SimRIS LoS evaluation failed: {exc}") from exc
    h = native["H"].reshape(-1)
    g = native["G"].reshape(-1) * _range_phase(d_g, _distance(ris, origin), wavelength)
    # AP and RIS are fixed so the AP-RIS range-phase offset is identically 0.
    # D is one physical AP-UE path, shared by all candidate panels, rather
    # than independently randomized for each candidate.
    if shared_direct is None:
        direct = np.array([native["D"][0, 0] * _range_phase(d_d, _distance(tx, origin), wavelength)])
    else:
        direct = None
    if cfg["channelModel"] == "rician":
        k_linear = 10 ** (cfg["kFactorDb"] / 10)
        h = _rician(h, residuals[0].at(np.zeros(3)), k_linear)
        g = _rician(g, residuals[1].at(displacement), k_linear)
        if direct is not None:
            direct = _rician(direct, residuals[2].at(displacement), k_linear)
    # Wall values describe power loss in dB. Scale the complex amplitude
    # before coherent summation, independently for reflected and direct paths.
    elements = h * g
    if reflected_loss_db:
        elements *= 10.0 ** (-reflected_loss_db / 20.0)
    direct_value = shared_direct
    if direct is not None:
        direct_value = complex(direct[0])
        if direct_loss_db:
            direct_value *= 10.0 ** (-direct_loss_db / 20.0)
    return elements, direct_value


def _lidar_config(nodes, human, cfg):
    if cfg["sensorMode"] == "none":
        return None, {}
    _require(human is not None, "LiDAR CSI observations require targetSource=human")
    sensor = _select(nodes, "lidar", None)
    p = sensor["params"]
    sensor_range = _param(p, ("range", "maxRange"), 20, 1, 200)
    noise = _param(p, ("noiseStd",), .025, 0, .25)
    scan_rate = _param(p, ("scanRate",), 10, 1, 1000)
    height = _param(human["params"], ("height",), 1.7, 1, 2.5)
    # Schedule a scan at frame zero and at frame-aligned intervals no
    # shorter than the configured scanner period. Between scans hold the
    # latest available estimate (never use a later scan or interpolation).
    period = max(1, math.ceil(1 / (scan_rate * cfg["dtMs"] / 1000) - 1e-12))
    return sensor, {
        "sensor_id": sensor["id"], "scan_rate_hz": scan_rate, "scan_period_frames": period,
        "actual_scan_rate_hz": 1000 / (period * cfg["dtMs"]), "range_m": sensor_range,
        "noise_std_m": noise, "human_height_m": height,
        "policy": "Known associated human point cloud; noisy range-gated XY centroid; causal sample-and-hold",
    }


def _lidar_observation(sensor, human_xyz, config, rng):
    from app.studio_sensing import _human_points
    points = _human_points(human_xyz, config["human_height_m"], rng, n=144)
    points += rng.normal(0, config["noise_std_m"], points.shape)
    visible = points[np.linalg.norm(points - np.array(_position(sensor)), axis=1) <= config["range_m"]]
    _require(len(visible) >= 16, "LiDAR target has insufficient in-range returns along the trajectory")
    # No coordinate truth is returned. Known association is an explicit
    # experimental assumption; no independent human detector is claimed.
    return np.median(visible[:, :2], axis=0).tolist()


def generate_csi_dataset(data, nodes, edges, settings, selection, *, environment=None):
    """Generate a bounded raw CSI capture and causally prepared lag windows."""
    start = perf_counter()
    cfg, p = _config(nodes, settings)
    # Reuse the canvas topology and endpoint validation. Its separate native
    # connect call budget counts rows rather than CSI trajectory frames;
    # enforce this mode's own stricter total call budget below.
    ap, ue, panels = _candidates(nodes, edges, selection, {**cfg, "samples": 1})
    _require(len(panels) <= 2, "CSI Time Series supports at most two parallel RIS panels")
    _require(cfg["profile"] != "groups" or len(panels) == 1,
             "Grouped CSI requires one selected RIS panel")
    _require(cfg["samples"] * cfg["trajectoryCount"] * len(panels) <= MAX_CALLS,
             f"Frames × trajectories × panels must not exceed {MAX_CALLS} native CSI evaluations")
    human = (_select(nodes, "human", p.get("humanName"))
             if cfg["targetSource"] == "human" else None)
    if human:
        cfg["humanName"] = human["name"]
    sensor, lidar_cfg = _lidar_config(nodes, human, cfg)
    candidates, wavelength, radio = _radio_config(ap, ue, panels, nodes, cfg)
    if cfg["profile"] == "groups":
        groups = [a.tolist() for a in np.array_split(
            np.arange(candidates[0]["ris_side"] ** 2), cfg["groupCount"])]
        channels = [f"g{i+1}" for i in range(len(groups))]
        if cfg["includeDirect"]:
            channels.append("direct")
    else:
        groups = []
        channels = [f"ris{i+1}" for i in range(len(panels))]
    num_features = 2 * len(channels) * cfg["history"] + (2 if sensor else 0)
    num_targets = 2 * len(channels)
    _require(num_features <= MAX_FEATURES and num_targets <= MAX_TARGETS
             and 5 + num_features + num_targets <= MAX_COLUMNS,
             "CSI profile × history exceeds Predictor feature/target/column limit; reduce history or groups")
    _require(cfg["samples"] * cfg["trajectoryCount"] <= MAX_ROWS,
             "CSI capture exceeds Predictor row limit")
    scene = _make_scene(nodes, edges, settings, ap, ue, panels, human, cfg)
    if sensor:
        scene["nodes"].append(deepcopy(sensor))
        scene["selection"]["lidar"] = sensor["id"]
    tx = np.array(_position(ap))
    ris_positions = [np.array(_position(r)) for r in panels]
    base = np.array(_position(human or ue))
    dt = cfg["dtMs"] / 1000
    raw_columns = ["trajectory_id", "step", "time_s"] + [
        f"csi_{ch}_{part}" for ch in channels for part in ("re", "im")
    ] + (["lidar_x_m", "lidar_y_m"] if sensor else [])
    rows, trajectory_info = [], []
    max_bound = 0.
    has_walls = environment is not None and bool(environment.walls)
    max_reflected_loss = [0.] * len(panels)
    reflected_frames = [0] * len(panels)
    max_direct_loss, direct_frames = 0., 0
    for trajectory in range(cfg["trajectoryCount"]):
        rng = _rng(cfg["seed"], trajectory, 0)
        origin = base + np.r_[rng.uniform(-cfg["positionJitterM"], cfg["positionJitterM"], 2), 0.]
        heading = cfg["headingDeg"] + rng.uniform(-cfg["headingJitterDeg"], cfg["headingJitterDeg"])
        angle = np.deg2rad(heading)
        velocity = cfg["speedMps"] * np.array([np.cos(angle), np.sin(angle), 0.])
        bound = _trajectory_doppler_bound(
            tx, ris_positions, candidates, origin, origin + velocity * ((cfg["samples"] - 1) * dt),
            wavelength, cfg)
        max_bound = max(max_bound, bound)
        trajectory_info.append({"trajectory_id": trajectory, "origin_m": origin.tolist(),
                                "velocity_mps": velocity.tolist(), "heading_deg": float(heading),
                                "doppler_bound_hz": bound})
        if cfg["channelModel"] == "rician":
            direct_residual = _PlaneWaveResidual(_rng(cfg["seed"], trajectory, 3), None, wavelength)
            residuals = [
                (_PlaneWaveResidual(_rng(cfg["seed"], trajectory, 1, i), candidate["ris_side"], wavelength),
                 _PlaneWaveResidual(_rng(cfg["seed"], trajectory, 2, i), candidate["ris_side"], wavelength),
                 direct_residual)
                for i, candidate in enumerate(candidates)
            ]
        else:
            residuals = [None] * len(panels)
        lidar_rng = _rng(cfg["seed"], trajectory, 4)
        lidar = None
        for step in range(cfg["samples"]):
            time_s = step * dt
            displacement = velocity * time_s
            rx = origin + displacement
            _require(np.all(np.abs(rx) <= 1e4),
                     "CSI trajectory exceeds canvas coordinate bounds")
            if sensor and step % lidar_cfg["scan_period_frames"] == 0:
                lidar = _lidar_observation(sensor, rx, lidar_cfg, lidar_rng)
            csi, direct = [], None
            direct_loss = 0.
            if has_walls and cfg["includeDirect"]:
                _, direct_loss = environment.check_line_of_sight(tx, rx)
                max_direct_loss = max(max_direct_loss, float(direct_loss))
                direct_frames += int(direct_loss > 0)
            for i, ris in enumerate(ris_positions):
                reflected_loss = 0.
                if has_walls:
                    losses = lightris_wall_losses(tx, ris, rx, environment)
                    reflected_loss = losses["wall_loss_dB"]
                    max_reflected_loss[i] = max(max_reflected_loss[i], reflected_loss)
                    reflected_frames[i] += int(reflected_loss > 0)
                elements, direct = _native_frame(
                    tx, ris, rx, origin, candidates[i]["ris_side"], wavelength,
                    cfg, radio, residuals[i], displacement, direct,
                    reflected_loss_db=reflected_loss, direct_loss_db=direct_loss)
                if cfg["profile"] == "groups":
                    csi.extend(complex(np.sum(elements[idx])) for idx in groups)
                    if cfg["includeDirect"]:
                        csi.append(direct)
                else:
                    # Known all-one RIS phase probe, unit amplitude. These are
                    # candidate CSI values for individual panels, not jointly
                    # coherent multi-panel transmission.
                    csi.append(complex(np.sum(elements) + direct))
            values = [float(part * CSI_SCALE) for coeff in csi for part in (coeff.real, coeff.imag)]
            row = [trajectory, step, time_s, *values, *(lidar if sensor else [])]
            _require(all(math.isfinite(v) and abs(v) <= 1e12 for v in row),
                     "Native CSI capture contains invalid numeric values")
            rows.append(row)
    warnings = [
        "Synthetic, narrowband SISO forced-LoS research model; not measured CSI or full spatially consistent SimRIS/3GPP.",
        "Native SimRIS deterministic LoS magnitudes and array steering are evaluated at each geometry. Carrier phase is exp(-j2π Δrange/λ) relative to each trajectory's initial deterministic phase; phase origin resets between trajectories.",
        "AP/RIS fixed; trajectories have constant XY velocity. There is no independent stochastic reseeding per CSI frame.",
        "Native scenario determines the RIS planar array orientation; canvas normal/FOV, diffraction and body scattering are not modeled. SimRIS published absolute scene preflight is not asserted.",
        "CSI is exact synthetic channel information under a fixed all-one phase probe or ideal simultaneous group sounding, not estimates from noisy RF pilots. The table uses real/imaginary coefficients × 1e6 (divide by 1e6 for complex amplitude).",
        "Windows use history up to and including anchor_step; labels are strictly future. Evaluate on whole held-out trajectories, or chronological purged windows. This does not establish real-environment generalization.",
    ]
    if has_walls:
        warnings.append(
            "Fixed canvas walls use 2D per-segment penetration loss, scaling complex amplitude "
            "by 10^(-loss_dB/20). Direct and reflected paths are attenuated separately before "
            "summing. This adds no scattering, diffraction or wall reflections. Crossing a wall "
            "edge can introduce a sharp change beyond the smooth-motion Doppler bound."
        )
    wall_loss_summary = {
        "model": "fixed-2d-penetration-v1",
        "wall_count": len(environment.walls) if has_walls else 0,
        "direct": {"affected_frames": direct_frames, "max_loss_db": max_direct_loss},
        "reflected": [
            {"panel": panel["name"], "affected_frames": reflected_frames[i],
             "max_loss_db": max_reflected_loss[i]}
            for i, panel in enumerate(panels)
        ],
    }
    if cfg["channelModel"] == "rician":
        warnings.append(
            f"Reduced Rician hop model: native LoS amplitude × sqrt(K/(K+1)) plus amplitude × "
            f"sqrt(1/(K+1)) times {RAYS} persistent, uniformly phased plane waves with fixed "
            "mobile azimuth and RIS angular projections. Fixed AP-RIS residual is constant per trajectory; "
            "the model omits native stochastic cluster births/deaths and detailed spatial consistency."
        )
    if len(panels) > 1:
        warnings.append("Parallel RIS links evaluated independently with one shared direct path; not coherent joint transmission.")
    if cfg["profile"] == "groups":
        warnings.append("Grouped channels are contiguous sums of element-wise G_i H_i; unit-amplitude group phase control is idealized, not element-level or hardware optimization.")
    if not cfg["includeDirect"]:
        warnings.append("Direct path explicitly disabled in SimRIS LoS evaluation.")
    if human:
        warnings.append("Virtual UE co-locates with the moving Human marker XYZ; no biological scattering or attenuation.")
    if sensor:
        warnings.append("LiDAR uses known-associated synthetic human surface returns, range gating, noise, and a causal held XY estimate. No human detection, occlusion rendering or calibrated LiDAR accuracy is claimed.")
    if cfg["speedMps"] == 0 and cfg["positionJitterM"] == 0 and cfg["channelModel"] == "los":
        warnings.append("Static LoS geometry and zero position jitter give identical deterministic CSI captures; learning or trajectory-generalization metrics will be uninformative.")
    provenance = {
        "mode": "csi-time-series-raw", "parameters": cfg,
        "channels": channels, "groups": groups, "candidates": candidates,
        "phase_bits": candidates[0]["phase_bits"],
        "scene": scene, "scene_fingerprint": _fingerprint(scene),
        "fingerprint": _table_fingerprint(raw_columns, rows),
        "dt_s": dt, "trajectory_count": cfg["trajectoryCount"], "raw_row_count": len(rows),
        "csi_scale": CSI_SCALE, "scale": CSI_SCALE, "wavelength_m": wavelength,
        "native_engine": "simris-los",
        "model": ("native-simris-los-temporal-v2-wall" if has_walls else "native-simris-los-temporal-v1"),
        "wall_loss": wall_loss_summary,
        "trajectory_info": trajectory_info, "lidar": lidar_cfg,
        "max_doppler_bound_hz": max_bound,
        **radio, "warnings": warnings,
    }
    raw_dataset = {"schema": DATASET_SCHEMA, "columns": raw_columns, "rows": rows,
                   "source_kind": "generated-csi-raw", "provenance": provenance}
    dataset = window_csi_sequences(raw_dataset, cfg["history"], cfg["horizon"])
    wp = dataset["provenance"]
    result = {
        "mode": "csi-time-series", "row_count": len(dataset["rows"]),
        "column_count": len(dataset["columns"]), "raw_row_count": len(rows),
        "trajectory_count": cfg["trajectoryCount"], "frames_per_trajectory": cfg["samples"],
        "channels": channels, "groups": groups, "candidates": candidates,
        "history": cfg["history"], "horizon": cfg["horizon"],
        "dt_ms": cfg["dtMs"], "forecast_horizon_ms": cfg["horizon"] * cfg["dtMs"],
        "task": "regression", "target": wp["target"],
        "suggested_targets": wp["suggested_targets"], "suggested_features": wp["suggested_features"],
        "fingerprint": wp["fingerprint"], "raw_fingerprint": provenance["fingerprint"],
        "scene_fingerprint": provenance["scene_fingerprint"], "csi_scale": CSI_SCALE,
        "native_engine": "simris-los", "channel_model": cfg["channelModel"],
        "wall_loss": wall_loss_summary,
        "max_doppler_hz": radio["max_doppler_hz"], "max_doppler_bound_hz": max_bound,
        "seed": cfg["seed"], "elapsed_seconds": perf_counter() - start,
        "warnings": wp.get("warnings", warnings),
    }
    return {"action": "dataset-generate", "dataset": dataset, "raw_dataset": raw_dataset,
            "result": result, "warnings": result["warnings"]}

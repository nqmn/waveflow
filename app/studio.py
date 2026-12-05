"""Stateless Studio adapter: run project snapshots through WaveFlow's engines.

No simulation state is shared between browser projects. RF physics, beam
algorithms and waveform generation remain in their existing Python modules.
"""
from collections import defaultdict
from contextlib import contextmanager
import json
import math
import shlex
from threading import RLock

from flask import Blueprint, jsonify, request
import numpy as np

from app.validators import InputValidator, ValidationError
from core import RISNetwork
from core.environment import Environment
from utils.lightris import lightris_wall_losses
from controller import RISController
from risnet import ScenarioExecutionService

bp = Blueprint("studio_api", __name__, url_prefix="/studio/api")
_EXECUTION_LOCK = RLock()
_SERVICE = ScenarioExecutionService()
_RF_TYPES = {"rf-source", "amp", "filter", "attenuator", "rf-receiver"}

_SWEEP_ALGORITHMS = {"linear", "coarse-fine", "hierarchical", "de"}
_CLI_HELP = """WaveFlow Studio CLI — commands operate on the current project snapshot.
help                          Show supported commands
status / list                 Inspect project nodes
connect [AP RIS UE]            Run selected RIS link
direct [AP UE]                 Run direct RF link
sweep [AP RIS UE] [FOV STEP]   Run selected beam-sweep algorithm
paths [AP UE]                 Find paths (alias: find_paths)
signal [AP RIS UE]             Show selected link metrics (alias: connect)
waveform [AP RIS UE]           Run OFDM analysis
cascade                        Analyze wired RF cascade
graph-run                      Execute typed wired component graph
temporal-run                   Execute finite temporal graph (project temporal_config)
experiment-run                 Execute a bounded study (project experiment_config)
validate                       Validate topology using WaveFlow
single-beam / phase-compare / simris-reference    Research calculations
multi-select / cooperative                        Multi-RIS reference models
lidar / tracking / ml-beam                         Synthetic sensor experiments
paper / liu2024 / vordonis2025                     Published calculation replay
nazar-channel / nazar-gnn                         LiDAR-RIS model and GNN
deepsense / zakeri-kd / sigma-isac / jrdb-human    Sensor data and predictive experiments
dataset-generate               Generate RF / CSI dataset from canvas or CLI builder
csi-forecast                   Run a held-out CSI forecasting reference
csi-window                     Prepare ordered raw CSI into lag windows
ml-train / ml-predict / ml-beam-evaluate          Wired standalone ML workflow
This CLI does not execute OS commands, read arbitrary files, or modify the project."""


def _mapping(value, label):
    if not isinstance(value, dict):
        raise ValidationError(f"{label} must be an object")
    return value


def _param(params, names, default):
    for name in names:
        if name in params:
            return params[name]
    return default


def _number(params, names, default, minimum=-1e9, maximum=1e9, integer=False):
    names = [names] if isinstance(names, str) else names
    value = _param(params, names, default)
    if isinstance(value, bool):
        raise ValidationError(f"{names[0]} must be numeric")
    try:
        val = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{names[0]} must be numeric")
    if not math.isfinite(val) or not minimum <= val <= maximum:
        raise ValidationError(f"{names[0]} must be between {minimum} and {maximum}")
    if integer and val != int(val):
        raise ValidationError(f"{names[0]} must be an integer")
    return int(val) if integer else val


def _choice(params, key, default, options):
    val = params.get(key, default)
    if not isinstance(val, str) or val not in options:
        raise ValidationError(f"{key} must be one of {', '.join(sorted(options))}")
    return val


def _json_safe(value):
    """Serialize arrays, scalar NumPy values and nonfinite results as valid JSON."""
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, complex):
        return {"real": _json_safe(value.real), "imag": _json_safe(value.imag)}
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items() if k != "algo_object"}
    if isinstance(value, (tuple, list)):
        return [_json_safe(v) for v in value]
    return value


@contextmanager
def _seeded(seed):
    # Existing algorithms seed numpy's legacy process-global RNG. Serialize Studio
    # executions and restore its state so successive GUI projects do not leak RNG.
    with _EXECUTION_LOCK:
        previous = np.random.get_state()
        try:
            np.random.seed(seed)
            yield
        finally:
            np.random.set_state(previous)


class StudioNetwork(RISNetwork):
    """Pin the selected engine for all calls made by native sweep algorithms."""

    def __init__(self, connect_options):
        super().__init__(enable_messaging=False, use_get_snr=False)
        self.connect_options = connect_options
        self.channel_models_used = set()
        self.channel_fallback_reasons = set()

    def connect(self, *args, **kwargs):
        options = {**self.connect_options, **kwargs}
        result = super().connect(*args, **options)
        if result.get("channel_model_used"):
            self.channel_models_used.add(result["channel_model_used"])
        if result.get("channel_model_fallback_reason"):
            self.channel_fallback_reasons.add(result["channel_model_fallback_reason"])
        return result


def _project(data):
    data = _mapping(data, "Project")
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    settings = _mapping(data.get("settings", {}), "Settings")
    selection = _mapping(data.get("selection", {}), "Selection")
    if not isinstance(nodes, list) or len(nodes) > 128:
        raise ValidationError("nodes must be a list with no more than 128 entries")
    if not isinstance(edges, list) or len(edges) > 256:
        raise ValidationError("edges must be a list with no more than 256 entries")
    from app.studio_graph import component_types
    node_types = component_types()
    parsed = []
    ids, names = set(), set()
    for n in nodes:
        node = _mapping(n, "Node")
        ident = InputValidator.validate_node_name(node.get("id"))
        name = InputValidator.validate_node_name(node.get("name", ident))
        if not ident or not name:
            raise ValidationError("Node ID/name cannot be empty")
        if ident in ids or name in names:
            raise ValidationError("Node IDs and names must be unique")
        ids.add(ident)
        names.add(name)
        kind = node.get("type")
        if not isinstance(kind, str) or kind not in node_types:
            raise ValidationError(f"Unsupported node type: {kind}")
        params = _mapping(node.get("params", {}), f"Parameters for {name}")
        pos = tuple(_number(node, key, 0, -1e4, 1e4) for key in ("x", "y", "z"))
        parsed.append({"id": ident, "name": name, "type": kind, "params": params,
                       "x": pos[0], "y": pos[1], "z": pos[2]})
    for edge in edges:
        edge = _mapping(edge, "Edge")
        if edge.get("source") not in ids or edge.get("target") not in ids:
            raise ValidationError("Every edge must reference existing node IDs")
    return parsed, edges, settings, selection


def _options(settings):
    return {
        "channel_model": _choice(settings, "engine", "lightris", {"lightris", "simris"}),
        "seed": _number(settings, "seed", 0, 0, 2**32 - 1, integer=True),
        "use_get_snr": False,
        "environment": _choice(settings, "environment", "indoor", {"indoor", "outdoor"}),
        "scenario": _number(settings, "scenario", 1, 1, 2, integer=True),
    }


def _freq(params, default=5.8):
    return _number(params, ["freqGHz", "frequencyGHz", "frequency_GHz"], default, 0.01, 300)


def _add_walls(environment, nodes):
    """Use identical parsed canvas walls for all propagation consumers."""
    for n in nodes:
        if n["type"] != "wall":
            continue
        x, y, p = n["x"], n["y"], n["params"]
        end = (_number(p, ["endX", "x2"], x + 2, -1e4, 1e4),
               _number(p, ["endY", "y2"], y, -1e4, 1e4))
        if (x, y) == end:
            raise ValidationError(f"Wall {n['name']} must have nonzero length")
        loss = _number(p, ["attenuationDb", "attenuation_dB"], 20, 0, 120)
        environment.add_wall((x, y), end, loss, name=n["name"])
    return environment


def _make_network(nodes, options):
    net = StudioNetwork(options)
    defaults = [n["params"] for n in nodes if n["type"] == "ap"]
    freq_default = _freq(defaults[0]) if defaults else 5.8
    # The existing topology validator assumes AP is first in native node order.
    for n in sorted(nodes, key=lambda n: n["type"] != "ap"):
        name, kind, p = n["name"], n["type"], n["params"]
        x, y, z = n["x"], n["y"], n["z"]
        if kind == "ap":
            net.add_ap(
                name, x, y, z,
                power_dBm=_number(p, ["powerDbm", "power_dBm"], 20, -100, 40),
                freq=_freq(p) * 1e9,
                bandwidth_MHz=_number(p, ["bandwidthMHz", "bandwidth_MHz"], 20, 0.1, 1000),
                antenna_gain_dBi=_number(p, ["antennaGainDb", "antenna_gain_dBi"], 3, -30, 50),
                noise_figure_dB=_number(p, ["noiseFigureDb", "noise_figure_dB"], 6, 0, 40),
            )
        elif kind == "ris":
            net.add_ris(
                name, x, y, z, N=_number(p, ["arraySize", "N"], 16, 2, 32, integer=True),
                bits=_number(p, "bits", 2, 1, 4, integer=True),
                freq=_freq(p, freq_default) * 1e9,
                max_angle_deg=_number(p, ["maxAngle", "max_angle_deg"], 90, 1, 90),
                normal_angle_deg=_number(p, ["normalAngle", "normal_angle_deg"], 0, -360, 360),
            )
        elif kind == "ue":
            net.add_ue(
                name, x, y, z,
                antenna_gain_dBi=_number(p, ["antennaGainDb", "antenna_gain_dBi"], 3, -30, 50),
                noise_figure_dB=_number(p, ["noiseFigureDb", "noise_figure_dB"], 6, 0, 40),
            )
    _add_walls(net.environment, nodes)
    controller = RISController(net, net.environment)
    net.set_controller(controller)
    return net


def _select(nodes, selection, kind):
    candidates = [n for n in nodes if n["type"] == kind]
    requested = selection.get(kind)
    if requested in ("", None):
        if len(candidates) == 1:
            return candidates[0]["name"]
        raise ValidationError(f"Select a {kind.upper()} (found {len(candidates)})")
    for n in candidates:
        if requested in (n["id"], n["name"]):
            return n["name"]
    raise ValidationError(f"Selected {kind.upper()} does not exist: {requested}")


def _phase_payload(net, ris_name):
    ris = net.get(ris_name)
    grid = ris.get_phase_grid()
    if grid is None:
        return None
    return {"ris_name": ris_name, "grid_size": ris.N, "bits": ris.bits, "phase_grid": grid}


def _sweep(net, ap, ris, ue, settings):
    algo = _choice(settings, "sweepAlgorithm", "coarse-fine", _SWEEP_ALGORITHMS)
    fov = _number(settings, "fov", 60, 1, 90)
    step = _number(settings, "step", 10, 1, 90)
    if step > 2 * fov:
        raise ValidationError("Sweep step must not exceed twice the FOV")
    from controller.beamsweeping import SweepAlgorithmLoader

    # Use the same registered algorithms as the CLI. ScenarioExecutionService's
    # legacy sweep currently covers only RISNetwork.sweep, not named algorithms.
    sweep = SweepAlgorithmLoader.get_algorithm(algo, net)
    raw = sweep.sweep(
        ap, ris, ue, fov=fov, step=step, seed=net.connect_options["seed"],
        enable_feedback=False, use_waveform=False,
    )
    trace = []
    for stage in ("coarse", "fine"):
        for angle, snr in zip(raw.get("local_" + stage, []), raw.get("snr_" + stage, [])):
            if snr is not None:
                trace.append({"angle_deg": float(angle), "snr_dB": float(snr), "stage": stage})
    best_angle = raw.get("best_local_angle_deg", raw.get("best_local_fine", raw.get("best_angle")))
    best_snr = raw.get("best_snr_db", raw.get("best_snr_fine", raw.get("best_snr")))
    result = dict(raw)
    result.update(algorithm=algo, best_angle_deg=best_angle, best_snr_dB=best_snr,
                  angle_reference="local codebook" if algo != "de" else "absolute azimuth")
    if algo == "de":
        result["engine_used"] = "de-localization internal measurement model"
    else:
        used = sorted(net.channel_models_used)
        engine = used[0] if len(used) == 1 else "mixed" if used else "unknown"
        result.update(engine_used=engine,
                      channel_model_requested=net.connect_options["channel_model"],
                      channel_model_used=engine,
                      channel_model_fallback_reason="; ".join(sorted(net.channel_fallback_reasons)) or None)
    if result.get("channel_model_used") == "lightris":
        result.update(lightris_wall_losses(
            net.get(ap).pos, net.get(ris).pos, net.get(ue).pos, net.environment
        ))
    result.pop("algo_object", None)
    return result, trace


def _instruments(config, seed):
    """Generate actual OFDM source samples; no claim that these are RX traces."""
    from core.waveform import OFDMSignal, OFDMReceiver

    source = OFDMSignal(config, num_symbols=2)
    samples = source.generate(seed=seed)
    time = [{"t_us": i * 1e6 / config.sampling_rate, "i": float(v.real), "q": float(v.imag)}
            for i, v in enumerate(samples[:512])]
    n = min(512, len(samples))
    block = samples[:n] * np.hanning(n)
    spec = np.fft.fftshift(np.fft.fft(block))
    freq = np.fft.fftshift(np.fft.fftfreq(n, d=1 / config.sampling_rate))
    db = 20 * np.log10(np.maximum(np.abs(spec) / max(np.max(np.abs(spec)), 1e-20), 1e-12))
    spectrum = [{"frequency_MHz": float(f / 1e6), "power_dB": float(d)}
                for f, d in zip(freq, db)]
    symbols = OFDMReceiver(config).remove_cp_and_fft(samples)[0, source.data_indices]
    constellation = [{"i": float(v.real), "q": float(v.imag)} for v in symbols[:224]]
    return {"time": time, "spectrum": spectrum, "constellation": constellation,
            "source": "OFDM TX source", "spectrum_unit": "dB relative to spectral peak",
            "frequency_reference": "complex baseband"}


def _cascade(nodes, edges):
    """Analyze a matched, single-path RF cascade with scikit-rf two-port networks."""
    try:
        import skrf
    except ImportError as exc:
        raise ValidationError("RF cascade requires the optional scikit-rf package") from exc

    rf = {n["id"]: n for n in nodes if n["type"] in _RF_TYPES}
    sources = [n for n in rf.values() if n["type"] == "rf-source"]
    receivers = [n for n in rf.values() if n["type"] == "rf-receiver"]
    if len(sources) != 1 or len(receivers) != 1:
        raise ValidationError("Cascade requires exactly one RF source and one RF receiver")
    outgoing, incoming = defaultdict(list), defaultdict(list)
    for e in edges:
        if e.get("source") in rf and e.get("target") in rf:
            if e.get("sourceHandle", "rf-out") != "rf-out" or e.get("targetHandle", "rf-in") != "rf-in":
                raise ValidationError("Cascade connections must be RF OUT → RF IN")
            outgoing[e["source"]].append(e["target"])
            incoming[e["target"]].append(e["source"])

    source, receiver = sources[0], receivers[0]
    ordered = []
    seen = set()
    cursor = source["id"]
    if incoming[cursor] or outgoing[receiver["id"]]:
        raise ValidationError("RF source must have no incoming and receiver no outgoing RF edge")
    while True:
        if cursor in seen:
            raise ValidationError("RF cascade contains a cycle")
        seen.add(cursor)
        if cursor == receiver["id"]:
            break
        if len(outgoing[cursor]) != 1:
            raise ValidationError("RF cascade must form one complete, unbranched chain")
        cursor = outgoing[cursor][0]
        if len(incoming[cursor]) != 1:
            raise ValidationError("RF cascade cannot merge multiple incoming stages")
        if cursor != receiver["id"]:
            ordered.append(rf[cursor])
    if len(seen) != len(rf):
        raise ValidationError("Connect all RF stages between source and receiver")

    freq = _freq(source["params"])
    input_power = _number(source["params"], ["powerDbm", "power_dBm"], -30, -100, 40)
    frequency = skrf.Frequency(freq, freq, 1, unit="ghz")
    cascaded = None
    total_gain = 1.0
    noise_factor = 1.0
    stages = []
    for n in ordered:
        p, kind = n["params"], n["type"]
        if kind == "amp":
            gain_db = _number(p, "gainDb", 15, -30, 50)
            nf_db = _number(p, "noiseFigureDb", 3, 0, 40)
        else:
            if "lossDb" in p:
                gain_db = -_number(p, "lossDb", 3, 0, 100)
            else:
                gain_db = _number(p, "gainDb", -3, -100, 0)
            nf_db = _number(p, "noiseFigureDb", -gain_db, 0, 100)
        gain = 10 ** (gain_db / 10)
        factor = 10 ** (nf_db / 10)
        # Matched S11/S22=0; S21 uses an amplitude ratio. Passive stages
        # are reciprocal; amplifier is unilateral. This is not full-wave EM.
        s = np.zeros((1, 2, 2), dtype=complex)
        s[0, 1, 0] = math.sqrt(gain)
        if kind != "amp":
            s[0, 0, 1] = math.sqrt(gain)
        network = skrf.Network(frequency=frequency, s=s, z0=50, name=n["name"])
        cascaded = network if cascaded is None else cascaded ** network
        noise_factor += (factor - 1) / total_gain  # Friis, linear units
        total_gain *= gain
        cumulative_gain = 20 * math.log10(abs(cascaded.s[0, 1, 0]))
        stages.append({"name": n["name"], "gain_dB": gain_db, "noise_figure_dB": nf_db,
                       "cumulative_gain_dB": cumulative_gain,
                       "cumulative_noise_figure_dB": 10 * math.log10(noise_factor),
                       "pwr_dBm": input_power + cumulative_gain})
    gain_db = 20 * math.log10(abs(cascaded.s[0, 1, 0])) if cascaded is not None else 0.0
    return {"gain_dB": gain_db, "noise_figure_dB": 10 * math.log10(noise_factor),
            "pwr_dBm": input_power + gain_db, "frequency_GHz": freq,
            "stages": stages, "engine": "scikit-rf", "input_power_dBm": input_power,
            "model": "matched 50-ohm ideal two-port models; Friis noise cascade"}


def run_project(data):
    nodes, edges, settings, selection = _project(data)
    action = data.get("action")
    if not isinstance(action, str) or action not in {
        "connect", "direct", "sweep", "paths", "waveform", "validate", "cascade",
        "single-beam", "phase-compare", "simris-reference", "multi-select", "cooperative", "lidar", "tracking", "ml-beam", "paper", "liu2024", "vordonis2025", "nazar-channel", "nazar-gnn", "deepsense", "zakeri-kd", "sigma-isac", "jrdb-human", "csi-forecast", "csi-window", "dataset-generate", "ml-train", "ml-predict", "ml-beam-evaluate", "graph-run", "temporal-run", "experiment-run",
    }:
        raise ValidationError("Unsupported Studio action")
    if action == "graph-run":
        from app.studio_graph import run_graph
        return run_graph(data, nodes, edges, settings, selection, run_project, _json_safe)
    if action == "temporal-run":
        from app.studio_temporal import run_temporal
        return run_temporal(data, nodes, edges, settings, selection, run_project, _json_safe)
    if action == "experiment-run":
        from app.studio_experiments import run_experiment
        return run_experiment(data, nodes, edges, settings, selection, run_project, _json_safe)
    if action == "csi-window":
        from app.studio_csi_window import prepare_csi_project
        return prepare_csi_project(data, nodes, edges)
    if action == "csi-forecast":
        from app.studio_csi_forecast import run_csi_forecast
        return run_csi_forecast(data, run_project)
    if action == "dataset-generate":
        generators = [node for node in nodes if node["type"] == "dataset-generator"]
        if len(generators) == 1 and generators[0]["params"].get("mode") == "csi-time-series":
            from app.studio_csi_dataset import generate_csi_dataset
            return generate_csi_dataset(
                data, nodes, edges, settings, selection, environment=_add_walls(Environment(), nodes)
            )
        if len(generators) == 1 and generators[0]["params"].get("mode") == "canvas":
            from app.studio_canvas_dataset import generate_canvas_dataset
            return generate_canvas_dataset(
                data, nodes, edges, settings, selection,
                run_project,
            )
        from app.studio_dataset import generate_dataset
        return generate_dataset(data, _seeded)
    if action in {"ml-train", "ml-predict", "ml-beam-evaluate"}:
        from app.studio_predictor import run_predictor
        if action == "ml-beam-evaluate":
            from app.studio_predictor_rf import evaluate_predicted_beam
            return evaluate_predicted_beam(data, nodes, edges, run_predictor, run_project)
        return run_predictor(data)
    # Research actions are additive adapters; their nested native link calls
    # use the existing validation, seed lock and engine selection.
    if action in {"single-beam", "phase-compare", "simris-reference"}:
        from app.studio_references import run_reference
        return run_reference(action, data, run_project)
    if action in {"multi-select", "cooperative"}:
        from app.studio_multiris import run_multiris
        return run_multiris(action, data, run_project)
    if action in {"lidar", "tracking", "ml-beam"}:
        from app.studio_sensing import run_sensing
        return run_sensing(action, data, run_project)
    if action == "liu2024":
        from app.studio_liu2024 import run_quantization_paper
        return run_quantization_paper(data)
    if action == "vordonis2025":
        from app.studio_vordonis2025 import run_aoa_paper
        return run_aoa_paper(data)
    if action == "paper":
        from app.studio_paper import run_paper
        return run_paper(data)
    if action == "nazar-channel":
        from app.studio_nazar2025 import run_nazar_channel
        return run_nazar_channel(data)
    if action == "nazar-gnn":
        from app.studio_nazar_gnn import run_nazar_gnn
        return run_nazar_gnn(data)
    if action == "deepsense":
        from app.studio_deepsense import run_deepsense
        return run_deepsense(data)
    if action == "zakeri-kd":
        from app.studio_zakeri2026 import run_zakeri_kd
        return run_zakeri_kd(data)
    if action == "sigma-isac":
        from app.studio_sigma2026 import run_sigma_isac
        return run_sigma_isac(data)
    if action == "jrdb-human":
        from app.studio_jrdb import run_jrdb_human
        return run_jrdb_human(data)
    options = _options(settings)
    with _seeded(options["seed"]):
        if action == "cascade":
            return {"action": action, "result": _cascade(nodes, edges)}
        net = _make_network(nodes, options)
        if action == "validate":
            from core.validation import WaveformValidator
            return {"action": action, "result": WaveformValidator(net).validate_topology()}
        ap, ue = _select(nodes, selection, "ap"), _select(nodes, selection, "ue")
        if action == "direct":
            los, loss = net.environment.check_line_of_sight(net.get(ap).pos, net.get(ue).pos)
            net.set_impairments({"direct_blockage_dB": loss})
            result = net.direct_link(ap, ue)
            result["pwr_dBm"] = result["rx_power_dBm"]
            result["line_of_sight"] = los
            return {"action": action, "result": result, "selection": {"ap": ap, "ue": ue}}
        if action == "paths":
            algo = _choice(settings, "pathAlgorithm", "dijkstra",
                           {"dijkstra", "astar", "greedy", "exhaustive"})
            if algo == "exhaustive" and len(net.nodes) > 10:
                raise ValidationError("Exhaustive path search is restricted to 10 nodes")
            paths = net.find_paths(ap, ue, algo)
            return {"action": action, "result": {"paths": paths, "algorithm": algo}, "paths": paths, "selection": {"ap": ap, "ue": ue},
                    "warnings": ["Path search uses the native WaveFlow path estimator, not the selected connect engine."]}
        ris = _select(nodes, selection, "ris")
        if action == "sweep":
            result, trace = _sweep(net, ap, ris, ue, settings)
            reply = {"action": action, "result": result, "trace": trace,
                     "selection": {"ap": ap, "ris": ris, "ue": ue}}
            if net.environment.walls and result.get("channel_model_used") != "lightris":
                reply["warnings"] = ["Canvas wall loss is only guaranteed for LightRIS link-based sweeps."]
            return reply
        if action == "waveform":
            from controller.waveform_controller import WaveformController
            controller = WaveformController(net, net.environment)
            ap_node = net.get(ap)
            controller.set_ofdm_config(
                bandwidth=ap_node.bandwidth_MHz * 1e6,
                center_freq=ap_node.freq,
                num_subcarriers=256,
            )
            result = controller.compute_waveform_snr(ap, ris, ue)
            return {"action": action, "result": result,
                    "selection": {"ap": ap, "ris": ris, "ue": ue},
                    "instruments": _instruments(controller.ofdm_config, 42),
                    "warnings": ["WaveformController is a simplified OFDM model independent of the selected connect engine; "
                                 "instrument traces are generated TX source samples (core source seed 42), not RX samples."]}
        result = _SERVICE.execute_connect(
            net, "<studio-project>", ap_name=ap, ris_name=ris, ue_name=ue,
            beam_angle_deg=(_number(settings, "beamAngle", 0, -360, 360)
                            if settings.get("beamAngle") is not None else None),
        ).result
        reply = {"action": action, "result": result, "phases": _phase_payload(net, ris),
                 "selection": {"ap": ap, "ris": ris, "ue": ue}}
        if net.environment.walls and result.get("channel_model_used") == "simris":
            reply["warnings"] = ["SimRIS Connect does not apply canvas wall loss. "
                                 "Use LightRIS Connect or the temporal Canvas CSI builder."]
        return reply


def _cli(data):
    command = data.get("command")
    if not isinstance(command, str) or len(command) > 512:
        raise ValidationError("Command must be a string of at most 512 characters")
    tokens = shlex.split(command)
    if not tokens or tokens == ["help"]:
        return {"output": _CLI_HELP}
    name = tokens[0].lower()
    args = tokens[1:]
    if name in ("list", "status"):
        if args:
            raise ValidationError(f"{name} takes no arguments")
        nodes, _, _, _ = _project(data)
        lines = [f"{len(nodes)} component(s) in project"]
        lines.extend(f"{n['name']} [{n['type']}] @ ({n['x']:g}, {n['y']:g}, {n['z']:g}) m" for n in nodes)
        return {"output": "\n".join(lines)}
    name = {"signal": "connect", "find_paths": "paths"}.get(name, name)
    if name not in {"connect", "direct", "sweep", "paths", "waveform", "validate", "cascade",
                    "single-beam", "phase-compare", "simris-reference", "multi-select", "cooperative", "lidar", "tracking", "ml-beam", "paper", "liu2024", "vordonis2025", "nazar-channel", "nazar-gnn", "deepsense", "zakeri-kd", "sigma-isac", "jrdb-human", "csi-forecast", "csi-window", "dataset-generate", "ml-train", "ml-predict", "ml-beam-evaluate", "graph-run", "temporal-run", "experiment-run"}:
        raise ValidationError("Unsupported command. Type help for the safe Studio command list.")
    run_data = {**data, "action": name,
                "selection": dict(_mapping(data.get("selection", {}), "Selection")),
                "settings": dict(_mapping(data.get("settings", {}), "Settings"))}
    if name in ("validate", "cascade", "single-beam", "phase-compare", "simris-reference", "multi-select", "cooperative", "lidar", "tracking", "ml-beam", "paper", "liu2024", "vordonis2025", "nazar-channel", "nazar-gnn", "deepsense", "zakeri-kd", "sigma-isac", "jrdb-human", "csi-forecast", "csi-window", "dataset-generate", "ml-train", "ml-predict", "ml-beam-evaluate", "graph-run", "temporal-run", "experiment-run"):
        valid_lengths = {0}
        kinds = []
    elif name in ("direct", "paths"):
        valid_lengths = {0, 2}
        kinds = ["ap", "ue"]
    elif name == "sweep":
        valid_lengths = {0, 3, 5}
        kinds = ["ap", "ris", "ue"]
    else:
        valid_lengths = {0, 3}
        kinds = ["ap", "ris", "ue"]
    if len(args) not in valid_lengths:
        raise ValidationError(f"Invalid arguments for {name}. Type help for usage.")
    if args:
        run_data["selection"].update(zip(kinds, args))
    if name == "sweep" and len(args) == 5:
        run_data["settings"].update(fov=args[3], step=args[4])
    result = run_project(run_data)
    summary = result["result"]
    # Keep verbose phase and sweep arrays out of terminal text; structured
    # results still reach the GUI's dedicated plots and inspectors.
    concise = {k: v for k, v in summary.items()
               if not isinstance(v, (list, dict, np.ndarray)) and k != "algo_object"}
    if "paths" in result:
        concise["paths"] = result["paths"]
    result["output"] = json.dumps(_json_safe(concise), indent=2, allow_nan=False)
    return result


def _execute(handler):
    try:
        # Larger snapshots are limited to the explicit dataset research actions.
        # Parse no more than 8 MB; never load a server path or fetch a user URL.
        if request.content_length and request.content_length > 8_000_000:
            return jsonify(error="Dataset project payload exceeds 8 MB"), 413
        data = _mapping(request.get_json(silent=True), "Project")
        if request.content_length and request.content_length > 1_000_000:
            command = data.get("command")
            command_action = command.split()[0].lower() if isinstance(command, str) and command.split() else ""
            dataset_actions = {"deepsense", "zakeri-kd", "jrdb-human", "csi-window", "ml-train", "ml-predict", "ml-beam-evaluate", "graph-run", "temporal-run", "experiment-run"}
            action = None
            if request.endpoint == "studio_api.api_validate_template":
                candidate = data.get("project")
                allowed = data.get("template_id") in ("14-deepsense-lidar", "15-zakeri-kd", "17-jrdb-human")
            else:
                candidate = data
                action = command_action if request.endpoint == "studio_api.api_cli" else data.get("action")
                allowed = isinstance(action, str) and action in dataset_actions
            if not allowed or not isinstance(candidate, dict) or (
                    action not in {"graph-run", "temporal-run", "experiment-run"} and not isinstance(candidate.get("dataset"), dict)):
                return jsonify(error="Project payload exceeds 1 MB (8 MB only for dataset/ML research)"), 413
        result = handler(data)
        return jsonify(_json_safe(result))
    except (ValidationError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        return jsonify(error=str(exc)), 400
    except Exception:
        from flask import current_app
        current_app.logger.exception("Studio simulation failed")
        return jsonify(error="Simulation failed; see server logs"), 500


@bp.route("/run", methods=["POST"])
def api_run():
    return _execute(run_project)


@bp.route("/cli", methods=["POST"])
def api_cli():
    return _execute(_cli)


@bp.route("/templates", methods=["GET"])
def api_templates():
    from app.studio_templates import list_templates
    return jsonify({"templates": list_templates()})


@bp.route("/templates/<template_id>", methods=["GET"])
def api_template(template_id):
    from app.studio_templates import get_template
    try:
        return jsonify({"template": get_template(template_id)})
    except ValidationError as exc:
        return jsonify(error=str(exc)), 404


@bp.route("/templates/validate", methods=["POST"])
def api_validate_template():
    from app.studio_templates import validate_template
    return _execute(lambda data: validate_template(data, run_project))

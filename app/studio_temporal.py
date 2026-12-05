"""Bounded discrete-time execution of the existing Studio component graph.

A Control Delay is a one-tick sample-and-hold of a beam command. Only its
incoming edge is delayed; all other dependencies must remain acyclic.
This is not a continuous-time channel, hardware scheduler or Doppler engine.
"""
from copy import deepcopy
import hashlib
import json

from app.validators import ValidationError

PORTS = {"control-delay": ({"control-in": "control"}, {"control-out": "control"})}
FAN_IN = set()
OPTIONAL_INPUTS = set()
HEAVY = set()
MAX_STEPS = 64
MAX_NODE_EXECUTIONS = 512
MAX_HEAVY_EXECUTIONS = 16
MAX_ROUTE_EXECUTIONS = 512
MAX_TEMPORAL_BYTES = 24_000_000
_MOVABLE = {"ue", "human", "iq-rx"}
_AXES = ("x", "y", "z")


def _number(params, key, default, low, high, integer=False):
    from app.studio import _number as studio_number
    try:
        return studio_number(params, key, default, low, high, integer=integer)
    except OverflowError as exc:
        raise ValidationError(f"{key} must be finite and between {low} and {high}") from exc


def _beam_state(artifact, nodes, *, source=None):
    """Retain the executable command, not bulky upstream solver diagnostics."""
    from app.studio_graph_rf import _absolute

    if not isinstance(artifact, dict) or artifact.get("kind") != "beam-command":
        raise ValidationError("Control Delay accepts only beam-command artifacts")
    raw = artifact.get("value")
    if not isinstance(raw, dict):
        raise ValidationError("Control Delay requires a valid beam-command value")
    origin = source if source is not None else raw.get("source")
    if not isinstance(origin, str) or not any(n["id"] == origin for n in nodes):
        raise ValidationError("Control Delay state requires an existing source component")
    value = {"azimuth_deg": _absolute(raw.get("azimuth_deg")),
             "angle_reference": "absolute azimuth", "source": origin}
    for dest, kind in (("ris_id", "ris"), ("ue_id", "ue")):
        ident = raw.get(dest)
        if ident is not None:
            if not isinstance(ident, str) or not any(n["id"] == ident and n["type"] == kind for n in nodes):
                raise ValidationError(f"Control Delay beam command has an invalid {dest}")
            value[dest] = ident
    fixed = raw.get("fixed_panel", False)
    if not isinstance(fixed, bool):
        raise ValidationError("Control Delay fixed_panel must be boolean")
    if fixed:
        value.update(fixed_panel=True, elevation_deg=_number(raw, "elevation_deg", 0, -90, 90))
    return {"kind": "beam-command", "value": value}


def validate_delay_state(state, nodes):
    """Every delay has independent, typed state scoped to this run only."""
    expected = {n["id"] for n in nodes if n["type"] == "control-delay"}
    if not isinstance(state, dict) or set(state) != expected:
        raise ValidationError("Temporal state must match all Control Delay components")
    return {ident: _beam_state(state[ident], nodes) for ident in sorted(expected)}


def _delay_output(node, inputs, ctx):
    artifact = deepcopy(ctx["delay_state"][node["id"]])
    tick = ctx["tick"]
    return {"control-out": artifact}, {
        "azimuth_deg": artifact["value"]["azimuth_deg"],
        "source_tick": tick - 1 if tick > 0 else None,
        "source_component": artifact["value"]["source"],
        "initialized": tick == 0,
        "model": "One-tick beam-command sample-and-hold; null source_tick denotes initial state",
    }


HANDLERS = {"control-delay": _delay_output}


def capture_delay_state(nodes, incoming, results, used_edges):
    """Capture all delayed inputs after every same-tick block has executed."""
    captured = {}
    for node in sorted(nodes, key=lambda n: n["id"]):
        if node["type"] != "control-delay":
            continue
        ident = node["id"]
        wire, = incoming[(ident, "control-in")]
        artifact = results[wire["source"]][wire["sourceHandle"]]
        try:
            captured[ident] = _beam_state(artifact, nodes, source=wire["source"])
        except ValidationError as exc:
            raise ValidationError(f"Component {node['name']} (control-delay): {exc}") from exc
        used_edges.append({**wire, "artifact_kind": artifact["kind"]})
    return captured


def _configuration(data, nodes):
    config = data.get("temporal_config", {})
    if not isinstance(config, dict) or set(config) - {"steps", "dt_s", "velocities_m_s"}:
        raise ValidationError("temporal_config accepts only steps, dt_s and velocities_m_s")
    steps = _number(config, "steps", 5, 1, MAX_STEPS, integer=True)
    dt = _number(config, "dt_s", 0.1, 0.001, 10)
    velocities = config.get("velocities_m_s", {})
    if not isinstance(velocities, dict):
        raise ValidationError("velocities_m_s must map movable node IDs to [vx, vy, vz]")
    targets = {node["id"]: node for node in nodes if node["type"] in _MOVABLE}
    normalized = {}
    for ident, vector in velocities.items():
        if ident not in targets:
            raise ValidationError("velocities_m_s can move only existing UE or human or IQ Receiver node IDs")
        if not isinstance(vector, list) or len(vector) != 3 or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) for v in vector):
            raise ValidationError("Velocity must be a three-element numeric [vx, vy, vz] vector")
        speeds = [_number({axis: value}, axis, 0, -100, 100) for axis, value in zip(_AXES, vector)]
        final = [targets[ident][axis] + v * ((steps - 1) * dt) for axis, v in zip(_AXES, speeds)]
        if any(not -1e4 <= val <= 1e4 for val in final):
            raise ValidationError("Temporal trajectory exceeds Studio position bounds (±10000 m)")
        normalized[ident] = speeds
    return {"steps": steps, "dt_s": dt, "velocities_m_s": normalized}


def _initial_state(nodes):
    return {n["id"]: _beam_state({"kind": "beam-command", "value": {
        "azimuth_deg": _number(n["params"], "initialAzimuthDeg", 0, -360, 360),
        "source": n["id"],
    }}, nodes) for n in nodes if n["type"] == "control-delay"}


def _snapshot(nodes, velocities, time_s):
    updated = deepcopy(nodes)
    positions = {}
    for n in updated:
        if n["id"] in velocities:
            for axis, v in zip(_AXES, velocities[n["id"]]):
                n[axis] += v * time_s
                # The native ideal radar uses the target's velocity parameters
                # unless its own explicit targetVelocity override is present.
                n["params"]["velocity" + axis.upper()] = v
        if n["type"] in _MOVABLE:
            positions[n["id"]] = [n[axis] for axis in _AXES]
    return updated, positions


def _encoded(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def run_temporal(data, nodes, edges, settings, selection, run_project, json_safe):
    """Replay the native graph in a finite timeline with causal state commits."""
    from app.studio_graph import HEAVY, _plan, register_research_components, run_graph

    register_research_components()
    config = _configuration(data, nodes)
    steps, dt = config["steps"], config["dt_s"]
    _plan(nodes, edges, temporal=True)
    state = _initial_state(nodes)
    executed_nodes = steps * len(nodes)
    heavy_work = steps * sum(n["type"] in HEAVY for n in nodes)
    ue_ids = {n["id"] for n in nodes if n["type"] == "ue"}
    route_work = steps * sum(e["target"] in ue_ids for e in edges)
    if executed_nodes > MAX_NODE_EXECUTIONS:
        raise ValidationError(f"Temporal run exceeds {MAX_NODE_EXECUTIONS} total node executions")
    if heavy_work > MAX_HEAVY_EXECUTIONS:
        raise ValidationError(f"Temporal run exceeds {MAX_HEAVY_EXECUTIONS} heavy block executions")
    if route_work > MAX_ROUTE_EXECUTIONS:
        raise ValidationError(f"Temporal run exceeds {MAX_ROUTE_EXECUTIONS} native candidate route evaluations")
    seed = _number(settings, "seed", 0, 0, 2**32 - 1, integer=True)
    initial_state = deepcopy(state)
    ticks = []
    warnings = [
        "Finite discrete-time simulation, not a real-time or continuous-time hardware runtime; "
        "each tick repeats the same native graph kernels.",
        "Project seed increments by one per tick modulo 2^32 (default base seed 0); explicit component "
        "seed overrides retain their original meaning. Samples are not a time-correlated channel process.",
        "UE/human/IQ Receiver movement is constant world-frame velocity from the initial position; explicit radar "
        "targetVelocity parameters override inferred target velocity. Separate specialized batch studies "
        "retain their native semantics and are not synchronized physical sensor streams.",
        "Control Delay retains executable beam angles, destination IDs and fixed-panel settings; "
        "upstream solver diagnostics remain in the originating tick's evidence.",
    ]
    tick_bytes = 0
    for tick in range(steps):
        time_s = tick * dt
        tick_seed = (seed + tick) % 2**32
        snapshot, positions = _snapshot(nodes, config["velocities_m_s"], time_s)
        tick_settings = {**settings, "seed": tick_seed}
        payload = {**data, "action": "graph-run", "nodes": snapshot, "settings": tick_settings}
        try:
            response = run_graph(payload, snapshot, edges, tick_settings, selection, run_project, json_safe,
                                 delay_state=state, tick=tick)
        except ValidationError as exc:
            raise ValidationError(f"Temporal tick {tick}: {exc}") from exc
        state = response["next_delay_state"]
        entry = {"tick": tick, "time_s": time_s, "seed": tick_seed, "positions_m": positions,
                 "graph": response["graph"], "result": response["result"], "warnings": response["warnings"]}
        tick_bytes += len(_encoded(entry))
        if tick_bytes > MAX_TEMPORAL_BYTES:
            raise ValidationError("Temporal evidence exceeds 24 MB; reduce steps or data sizes")
        ticks.append(entry)
    temporal = {"schema": "waveflow-temporal-v1", "config": config, "initial_delay_state": initial_state,
                "final_delay_state": state, "ticks": ticks}
    evidence_bytes = len(_encoded(temporal))
    if evidence_bytes > MAX_TEMPORAL_BYTES:
        raise ValidationError("Temporal evidence exceeds 24 MB; reduce steps or data sizes")
    fingerprint = hashlib.sha256(_encoded({"schema": temporal["schema"], "config": config,
                                            "initial_graph_sha256": ticks[0]["result"]["graph_sha256"]})).hexdigest()
    return {"action": "temporal-run", "result": {"steps": steps, "dt_s": dt,
             "executed_nodes": executed_nodes, "delay_nodes": len(state), "heavy_executions": heavy_work,
             "route_executions": route_work, "temporal_sha256": fingerprint, "evidence_bytes": evidence_bytes},
            "temporal": temporal, "warnings": warnings}

"""Typed DAG runtime for the Studio component canvas.

Edges carry actual in-memory artifacts, not UI decorations. RF handlers delegate
to native WaveFlow actions; migrated research components execute the same
methods through typed dependencies. No arbitrary code, paths or URLs execute.
"""
from collections import defaultdict
import hashlib
import heapq
import json
from threading import RLock

from app.validators import ValidationError

# This is the backend execution contract; labels and colours are UI-only.
PORTS = {
    "ap": ({}, {"rf-out": "rf"}),
    "ris": ({"rf-in": "rf", "control-in": "control"}, {"rf-out": "rf"}),
    "ue": ({"rf-in": "rf"}, {"sensor-out": "sensor"}),
    "wall": ({}, {}),
    "human": ({}, {}),
    "rf-source": ({}, {"rf-out": "rf"}),
    "amp": ({"rf-in": "rf"}, {"rf-out": "rf"}),
    "filter": ({"rf-in": "rf"}, {"rf-out": "rf"}),
    "attenuator": ({"rf-in": "rf"}, {"rf-out": "rf"}),
    "rf-receiver": ({"rf-in": "rf"}, {"sensor-out": "sensor"}),
    "lidar": ({}, {"sensor-out": "sensor"}),
    "camera": ({}, {"sensor-out": "sensor"}),
    "radar": ({}, {"sensor-out": "sensor"}),
    "data-input": ({}, {"sensor-out": "sensor"}),
    "dataset-generator": ({}, {"sensor-out": "sensor"}),
    "features": ({"sensor-in": "sensor"}, {"ml-out": "ml"}),
    "ml": ({"ml-in": "ml"}, {"control-out": "control"}),
    "ml-predictor": ({"ml-in": "ml"}, {"control-out": "control"}),
    "prediction-output": ({"control-in": "control"}, {}),
    "controller": ({"control-in": "control"}, {"control-out": "control"}),
    "beam-sweep": ({}, {"control-out": "control"}),
    "codebook": ({}, {"control-out": "control"}),
    "phase-controller": ({"control-in": "control"}, {"control-out": "control"}),
    "rf-metrics": ({"sensor-in": "sensor"}, {"sensor-out": "sensor"}),
    "waveform-analysis": ({}, {"sensor-out": "sensor"}),
    "path-selection": ({}, {"sensor-out": "sensor"}),
}

# Multi-input semantics are explicitly implemented by these three handlers.
FAN_IN = {("ue", "rf-in"), ("features", "sensor-in"), ("rf-metrics", "sensor-in")}
OPTIONAL_INPUTS = {("ris", "control-in"), ("phase-controller", "control-in")}
MAX_NODES = 48
MAX_HEAVY = 8
MAX_OUTPUT_BYTES = 24_000_000
HEAVY = {"dataset-generator", "ml-predictor", "ml", "beam-sweep", "waveform-analysis", "path-selection"}
CONTEXT = {"human", "wall"}


# Research, baseband and opt-in temporal stages extend the same registry. Import lazily
# so numerical kernels can themselves import Studio's validated native helpers.
_RESEARCH_MODULES = (
    "app.studio_graph_research_rf",
    "app.studio_graph_research_sensing",
    "app.studio_graph_research_ml",
    "app.studio_graph_research_csi",
    "app.studio_temporal",
    "app.studio_iq",
    "app.studio_iq_propagation",
)
_RESEARCH_HANDLERS = {}
_research_registered = False
_RESEARCH_LOCK = RLock()


def register_research_components():
    """Register the finite built-in research, baseband and temporal extensions exactly once."""
    global _research_registered
    with _RESEARCH_LOCK:
        if _research_registered:
            return
        from importlib import import_module
        extensions = [import_module(name) for name in _RESEARCH_MODULES]
        ports, handlers = {}, {}
        fan_in, optional, heavy = set(), set(), set()
        for module in extensions:
            if set(module.PORTS) != set(module.HANDLERS) or (set(module.PORTS) & (set(PORTS) | set(ports))):
                raise RuntimeError("Invalid research component registry")
            ports.update(module.PORTS)
            handlers.update(module.HANDLERS)
            fan_in.update(module.FAN_IN)
            optional.update(module.OPTIONAL_INPUTS)
            heavy.update(module.HEAVY)
        PORTS.update(ports)
        FAN_IN.update(fan_in)
        OPTIONAL_INPUTS.update(optional)
        HEAVY.update(heavy)
        _RESEARCH_HANDLERS.update(handlers)
        _research_registered = True


def component_types():
    register_research_components()
    return frozenset(PORTS)


def _plan(nodes, edges, *, temporal=False):
    """Validate all wires, then order same-tick dependencies by stable ID."""
    if not nodes or len(nodes) > MAX_NODES:
        raise ValidationError(f"Component graph requires 1–{MAX_NODES} nodes")
    if sum(n["type"] in HEAVY for n in nodes) > MAX_HEAVY:
        raise ValidationError(f"Component graph supports at most {MAX_HEAVY} heavy blocks per run")
    by_id = {n["id"]: n for n in nodes}
    if not temporal and any(n["type"] == "control-delay" for n in nodes):
        raise ValidationError("Control Delay requires temporal-run (not graph-run)")
    if all(n["type"] in CONTEXT for n in nodes):
        raise ValidationError("Component graph needs at least one executable source or block")
    incoming = defaultdict(list)
    outgoing = defaultdict(list)
    degree = dict.fromkeys(by_id, 0)
    edge_keys, edge_ids = set(), set()
    for index, e in enumerate(edges):
        src, dst = e["source"], e["target"]
        out, inp = e.get("sourceHandle"), e.get("targetHandle")
        if not isinstance(out, str) or not isinstance(inp, str):
            raise ValidationError("Graph edges require explicit source and target handles")
        src_ports, dst_ports = PORTS[by_id[src]["type"]][1], PORTS[by_id[dst]["type"]][0]
        if src == dst or out not in src_ports or inp not in dst_ports or src_ports[out] != dst_ports[inp]:
            raise ValidationError(f"Incompatible graph connection: {src}.{out} → {dst}.{inp}")
        key = (src, out, dst, inp)
        edge_id = e.get("id", f"edge-{index}")
        if not isinstance(edge_id, str) or not edge_id or edge_id in edge_ids or key in edge_keys:
            raise ValidationError("Graph connections and edge IDs must be unique")
        edge_ids.add(edge_id)
        edge_keys.add(key)
        port = (dst, inp)
        if incoming[port] and (by_id[dst]["type"], inp) not in FAN_IN:
            raise ValidationError(f"{dst}.{inp} accepts only one input")
        entry = {"id": edge_id, "source": src, "sourceHandle": out,
                 "target": dst, "targetHandle": inp, "domain": src_ports[out]}
        if temporal and by_id[dst]["type"] == "control-delay":
            # This wire commits state at the end of the tick. The output is
            # available at its beginning, independent of the current input.
            entry["delay_ticks"] = 1
        incoming[port].append(entry)
        outgoing[src].append(entry)
        if not entry.get("delay_ticks"):
            degree[dst] += 1
    for node in nodes:
        kind = node["type"]
        for port in PORTS[kind][0]:
            if not incoming[(node["id"], port)] and (kind, port) not in OPTIONAL_INPUTS:
                raise ValidationError(f"Required input {node['id']}.{port} is not connected")
    ready = [i for i, d in degree.items() if d == 0]
    heapq.heapify(ready)
    order = []
    while ready:
        ident = heapq.heappop(ready)
        order.append(ident)
        for e in outgoing[ident]:
            if e.get("delay_ticks"):
                continue
            degree[e["target"]] -= 1
            if degree[e["target"]] == 0:
                heapq.heappush(ready, e["target"])
    if len(order) != len(nodes):
        if temporal:
            raise ValidationError("Component graph contains a same-tick cycle; "
                                  "feedback loops need an explicit Control Delay in temporal-run")
        raise ValidationError("Component graph contains a cycle; feedback loops need a temporal runtime")
    return by_id, incoming, outgoing, order


def run_graph(data, nodes, edges, settings, selection, run_project, json_safe,
              *, delay_state=None, tick=None):
    """Execute each block once in topological order; return trace + artifacts."""
    from app.studio_graph_rf import HANDLERS as rf
    from app.studio_graph_sensors import HANDLERS as sensors
    from app.studio_graph_ml import HANDLERS as ml

    register_research_components()
    handlers = {**rf, **sensors, **ml, **_RESEARCH_HANDLERS}
    if set(handlers) != set(PORTS):
        raise RuntimeError("Component handler registry does not match the graph port contract")
    temporal = delay_state is not None
    by_id, incoming, outgoing, order = _plan(nodes, edges, temporal=temporal)
    ctx = {"data": data, "nodes": nodes, "edges": edges, "settings": settings,
           "selection": selection, "run_project": run_project}
    if temporal:
        from app.studio_temporal import validate_delay_state
        if type(tick) is not int or tick < 0:
            raise ValidationError("Temporal graph execution requires a nonnegative integer tick")
        delay_state = validate_delay_state(delay_state, nodes)
        ctx.update(delay_state=delay_state, tick=tick)
    # Fingerprint the executable configuration, not schematic screen coordinates.
    source = {k: data[k] for k in ("dataset", "predictor_model", "predictor_models", "datasets")
              if k in data}
    canonical = {"nodes": sorted(nodes, key=lambda n: n["id"]),
                 "edges": sorted((e["source"], e["sourceHandle"], e["target"], e["targetHandle"])
                                 for entries in outgoing.values() for e in entries),
                 "settings": settings, "selection": selection, **source}
    if temporal:
        canonical.update(delay_state=delay_state, tick=tick)
    try:
        fingerprint = hashlib.sha256(json.dumps(canonical, sort_keys=True, allow_nan=False,
                                                  separators=(",", ":")).encode()).hexdigest()
    except (TypeError, ValueError) as exc:
        raise ValidationError("Graph settings, parameters and artifacts must be finite JSON") from exc

    results = {}
    trace, used_edges, warnings = [], [], []
    output_bytes = 0
    for ident in order:
        node = by_id[ident]
        inputs = {}
        for port in PORTS[node["type"]][0]:
            # Sort fan-in independently of the drawing/edge array order.
            wires = sorted(incoming[(ident, port)], key=lambda e: (e["source"], e["sourceHandle"]))
            wires = [e for e in wires if not e.get("delay_ticks")]
            inputs[port] = [results[e["source"]][e["sourceHandle"]] for e in wires]
            used_edges.extend({**e, "artifact_kind": artifact["kind"]}
                              for e, artifact in zip(wires, inputs[port]))
        try:
            outputs, summary = handlers[node["type"]](node, inputs, ctx)
        except (ValidationError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            raise ValidationError(f"Component {node['name']} ({node['type']}): {exc}") from exc
        allowed = PORTS[node["type"]][1]
        if not isinstance(outputs, dict) or set(outputs) != set(allowed):
            raise RuntimeError(f"Invalid output port contract from {ident}")
        for artifact in outputs.values():
            if (not isinstance(artifact, dict) or not isinstance(artifact.get("kind"), str)
                    or "value" not in artifact):
                raise RuntimeError(f"Invalid artifact from {ident}")
        if not isinstance(summary, dict):
            raise RuntimeError(f"Invalid execution summary from {ident}")
        record = {"id": ident, "name": node["name"], "type": node["type"],
                  "outputs": outputs, "summary": summary}
        record = json_safe(record)
        output_bytes += len(json.dumps(record, allow_nan=False, separators=(",", ":")).encode())
        if output_bytes > MAX_OUTPUT_BYTES:
            raise ValidationError("Graph evidence exceeds 24 MB; split the study or reduce data sizes")
        # Keep native artifact semantics for downstream consumers; JSON serialise evidence separately.
        results[ident] = outputs
        trace.append(record)
        notes = summary.get("warnings", [])
        if isinstance(notes, list):
            warnings.extend(f"{ident}: {w}" for w in notes if isinstance(w, str))
    if temporal:
        from app.studio_temporal import capture_delay_state
        next_state = capture_delay_state(nodes, incoming, results, used_edges)
        warnings.insert(0, "Same-tick dependencies are acyclic; Control Delay inputs commit only after the tick.")
    else:
        warnings.insert(0, "Graph execution is a finite acyclic simulation, not a continuous feedback or hardware runtime. "
                           "Reference validation compares graph results with immutable original criteria.")
    response = {
        "action": "graph-run",
        "result": {"executed_nodes": len(nodes), "edges": len(used_edges),
                   "context_nodes": sum(n["type"] in CONTEXT for n in nodes),
                   "graph_sha256": fingerprint, "evidence_bytes": output_bytes},
        "graph": {"schema": "waveflow-component-graph-v1", "order": order,
                  "nodes": trace, "edges": used_edges},
        "warnings": list(dict.fromkeys(warnings)),
    }
    if temporal:
        response["next_delay_state"] = next_state
    return response

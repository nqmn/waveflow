"""RF research graph blocks that operate on explicit wired inputs.

The legacy experimental formulas remain the numerical kernels. Native RF
metrics are consumed rather than recalculated for link diagnostics and
selection. Idealized field/array analyses use geometry from connected paths;
their outputs are intentionally separate from native SNR. Literature replay
uses published measurement/array parameters, not illustrative RF geometry.
"""
from copy import deepcopy

from app.studio_graph_rf import _artifact, _one, _node, _route_payload
from app.validators import ValidationError

PORTS = {
    "rf-analysis": ({"sensor-in": "sensor"}, {"sensor-out": "sensor"}),
    "measurement-replay": ({}, {"sensor-out": "sensor"}),
    "measurement-analysis": ({"sensor-in": "sensor"}, {"sensor-out": "sensor"}),
    "quantization-analysis": ({}, {"sensor-out": "sensor"}),
}
FAN_IN = set()
OPTIONAL_INPUTS = set()
HEAVY = {"rf-analysis", "quantization-analysis"}

# Reusable analysis methods, never template IDs or client-supplied callables.
_RF_MODES = {
    "single-beam": "beam-pattern",
    "phase-compare": "phase-bits",
    "multi-select": "parallel-selection",
    "cooperative": "coherent-combination",
    "simris-reference": "published-los",
    "vordonis2025": "column-row-aoa",
}


def _report(run, method, **summary):
    warnings = run.get("warnings", [])
    return {"sensor-out": _artifact("research-result", run)}, {
        "method": method, "scope": "Explicit research model, not a physical measurement",
        "result_fields": len(run["result"]), "warnings": warnings, **summary,
    }


def _paths(node, inputs, ctx, multiple):
    metrics = _one(node, inputs, "sensor-in", {"rf-metrics"})["value"]
    links = metrics["links"]
    if multiple:
        if not 2 <= len(links) <= 8:
            raise ValidationError("Parallel RF analysis requires 2–8 wired RIS paths")
    elif len(links) != 1:
        raise ValidationError("Single-panel RF analysis requires exactly one wired RIS path")
    paths = []
    for link in links:
        route = link.get("route", [])
        if len(route) != 3 or link.get("action") != "connect":
            raise ValidationError("RF analysis requires AP → RIS → UE, not a direct or cascade link")
        chain = [_node(ctx, ident) for ident in route]
        if [n["type"] for n in chain] != ["ap", "ris", "ue"]:
            raise ValidationError("Invalid RF analysis route")
        paths.append((chain, link))
    # Multiple RIS references are same-transmitter, same-receiver experiments.
    # Preserve the deterministic panel name order of the original kernel.
    if len({(chain[0]["id"], chain[2]["id"]) for chain, _ in paths}) != 1:
        raise ValidationError("Parallel RF analysis requires a common AP and UE")
    if len({chain[1]["id"] for chain, _ in paths}) != len(paths):
        raise ValidationError("Each candidate must contain a distinct RIS")
    return sorted(paths, key=lambda path: path[0][1]["name"])


def _rf_analysis(node, inputs, ctx):
    from app.studio import _choice
    from app.studio_references import _beam_pattern_from_native, _phase_compare, _simris_reference
    from app.studio_multiris import _cooperative, _rank_native_links
    from app.studio_vordonis2025 import run_aoa_paper

    params = node["params"]
    mode = _choice(params, "mode", "beam-pattern", set(_RF_MODES.values()))
    multiple = mode in {"parallel-selection", "coherent-combination"}
    paths = _paths(node, inputs, ctx, multiple)
    (ap, ris, ue), first = paths[0]
    selection = {"ap": ap["name"], "ris": ris["name"], "ue": ue["name"]}
    if mode == "beam-pattern":
        run = _beam_pattern_from_native(ap, ris, {
            "action": "connect", "result": first["result"], "phases": first["phases"],
            "selection": selection,
        })
    elif mode == "parallel-selection":
        run = _rank_native_links(ap, ue, [
            (chain[1], link["result"]) for chain, link in paths
        ])
        # Legacy explanatory text said no graph execution; the new artifact
        # is explicitly graph-derived, with the same independent-link model.
        run["warnings"][1] = ("Independent wired native links are ranked by SNR; no simultaneous RIS "
                              "combination, serial multi-hop or channel coupling is implied.")
    elif mode == "coherent-combination":
        # The ideal scalar-field kernel uses fresh path coefficients from
        # exactly the RIS candidates supplied by this receiver, not the native
        # metrics or unrelated panels elsewhere in the canvas.
        panels = [chain[1] for chain, _ in paths]
        geometry = [ap, *panels, ue, *[n for n in ctx["nodes"] if n["type"] == "wall"]]
        geometry_ids = {n["id"] for n in geometry}
        edges = [e for e in ctx["edges"] if e["source"] in geometry_ids
                 and e["target"] in geometry_ids]
        run = _cooperative(geometry, edges, ap, ue, panels)
        run["warnings"][2] = ("Not LightRIS, SimRIS, serial multi-hop or full-wave EM. Geometry "
                              "comes from the connected parallel RF paths; native link SNR "
                              "does not enter the ideal coherent-field calculation.")
    else:
        project = _route_payload(ctx, "connect", first["route"], selection=selection)
        if mode == "phase-bits":
            # The four-bit sweep is a new controlled native solve at each
            # bit setting. Use the same requested azimuth as the wired link,
            # including an explicit phase-controller command if present.
            has_wired_control = any(e["target"] == ris["id"] and e.get("targetHandle") == "control-in"
                                    for e in ctx["edges"])
            if has_wired_control:
                requested = first["result"].get("beam_angle_requested_deg")
                if requested is None:
                    raise ValidationError("Native phase sweep requires the wired requested azimuth")
                project["settings"]["beamAngle"] = requested
            run = _phase_compare(project, ctx["run_project"])
        elif mode == "published-los":
            run = _simris_reference(project)
        else:
            if "paperEnvironment" in params:
                project["settings"]["paperEnvironment"] = params["paperEnvironment"]
            run = run_aoa_paper(project)
        if mode in {"published-los", "column-row-aoa"}:
            run["warnings"].append("Geometry is derived from the wired path. This separate ideal "
                                   "model does not reuse native receiver SNR as ground truth.")
    return _report(run, mode, input_routes=[link["route"] for _, link in paths])


_MEASUREMENT_FIELDS = {
    "paperEvmOffPct": (57.30, 0.001, 1000),
    "paperEvmOnPct": (24.39, 0.001, 1000),
    "paperRssiOffDbm": (-56.82, -200, 100),
    "paperRssiOnDbm": (-43.71, -200, 100),
}


def _measurement_replay(node, inputs, ctx):
    from app.studio_paper import _measurement
    values = {key: _measurement(node["params"], key, default, low, high)
              for key, (default, low, high) in _MEASUREMENT_FIELDS.items()}
    return {"sensor-out": _artifact("evm-rssi-observations", {
        "values": values, "provenance": "Published/edited SDR observations, not simulated RF power",
    })}, {"observations": values, "scope": "Measurement replay input"}


def _measurement_analysis(node, inputs, ctx):
    from app.studio_paper import run_paper
    observations = _one(node, inputs, "sensor-in", {"evm-rssi-observations"})["value"]
    # Only connected observations (never arbitrary canvas settings) determine
    # the EVM, SNR and two competing BER conventions.
    run = run_paper({"settings": observations["values"]})
    return _report(run, "evm-rssi-ber", input_provenance=observations["provenance"])


def _quantization_analysis(node, inputs, ctx):
    from app.studio_liu2024 import run_quantization_paper
    # The benchmark's 1×256 array and incidence/target directions are fixed
    # by the published experiment. Only the random prephase baseline seed is
    # editable. No dummy 2D/3D geometry is used to suggest otherwise.
    seed = node["params"].get("liuSeed", 42)
    return _report(run_quantization_paper({"settings": {"liuSeed": seed}}),
                   "binary-lobes-map-fusion")


HANDLERS = {
    "rf-analysis": _rf_analysis,
    "measurement-replay": _measurement_replay,
    "measurement-analysis": _measurement_analysis,
    "quantization-analysis": _quantization_analysis,
}


def _block(ident, kind, dx, dy, params=None):
    return {"id": ident, "name": ident, "type": kind, "x": 0, "y": 0, "z": 0,
            "dx": dx, "dy": dy, "params": params or {}}


def _data_edge(source, target):
    return {"id": f"{source}-{target}-sensor", "source": source, "target": target,
            "sourceHandle": "sensor-out", "targetHandle": "sensor-in"}


def migrate(project, action):
    """Build the editable graph from a frozen RF research configuration."""
    data = deepcopy(project)
    if action == "paper":
        params = {k: data["settings"].pop(k, default)
                  for k, (default, _, _) in _MEASUREMENT_FIELDS.items()}
        data.update(nodes=[_block("MEAS1", "measurement-replay", 35, 120, params),
                           _block("AUDIT1", "measurement-analysis", 285, 120)],
                    edges=[_data_edge("MEAS1", "AUDIT1")],
                    selection={"ap": "", "ris": "", "ue": ""})
        return data, "AUDIT1"
    if action == "liu2024":
        seed = data["settings"].pop("liuSeed", 42)
        data.update(nodes=[_block("QUANT1", "quantization-analysis", 35, 120, {"liuSeed": seed})],
                    edges=[], selection={"ap": "", "ris": "", "ue": ""})
        return data, "QUANT1"
    if action not in _RF_MODES:
        raise ValidationError("Unsupported RF research configuration")
    params = {"mode": _RF_MODES[action]}
    if action == "vordonis2025":
        params["paperEnvironment"] = data["settings"].pop(
            "paperEnvironment", data["settings"].get("environment", "outdoor"))
    ue = next(n for n in data["nodes"]
              if n["type"] == "ue" and data["selection"]["ue"] in (n["name"], n["id"]))
    data["nodes"].append(_block("RFA1", "rf-analysis", ue["dx"] + 255, ue["dy"], params))
    data["edges"].append(_data_edge(ue["id"], "RFA1"))
    return data, "RFA1"

"""Reusable research data, geometry and learned-model graph components.

The specialized studies share the original validated numerical kernels, but
receive actual upstream scene/measurement artifacts rather than a template
ID or a hidden legacy project. Measured datasets are never substituted with
synthetic fixtures unless the temporal-beam source explicitly uses that mode.
"""
from copy import deepcopy

from app.validators import ValidationError


PORTS = {
    "multiuser-scene": ({"sensor-in": "sensor"}, {"sensor-out": "sensor"}),
    "multiuser-channel": ({"sensor-in": "sensor"}, {"sensor-out": "sensor"}),
    "multiuser-gnn": ({"sensor-in": "sensor"}, {"sensor-out": "sensor"}),
    "research-dataset": ({}, {"sensor-out": "sensor"}),
    "beam-ranking-model": ({"sensor-in": "sensor"}, {"sensor-out": "sensor"}),
    "pedestrian-phase-model": ({"sensor-in": "sensor", "rf-in": "rf"}, {"sensor-out": "sensor"}),
}
FAN_IN = {("multiuser-scene", "sensor-in")}
OPTIONAL_INPUTS = set()
HEAVY = {"multiuser-channel", "multiuser-gnn", "research-dataset", "beam-ranking-model", "pedestrian-phase-model"}

CHANNEL_DEFAULTS = {
    "nazarSeed": 42, "nazarRicianK": 10, "nazarDownlinkDbm": 20,
    "nazarUplinkDbm": 5, "nazarNoiseDbm": -100, "nazarPilotLength": 15,
}
GNN_DEFAULTS = {
    "seed": 42, "gnn_antennas": 8, "gnn_elements": 100, "gnn_pilots": 15,
    "gnn_epochs": 60, "gnn_train_scenes": 128, "gnn_test_scenes": 32,
    "gnn_downlink_dbm": 20, "gnn_uplink_dbm": 5, "gnn_noise_dbm": -100,
    "gnn_rician_k": 10, "gnn_location_noise_m": 0.25, "gnn_position_jitter_m": 12,
}
KD_DEFAULTS = {"zakeriSeed": 42, "zakeriEpochs": 24, "zakeriGeneratorSteps": 100,
               "zakeriSyntheticSamples": 512}


def _artifact(kind, value):
    return {"sensor-out": {"kind": kind, "value": value}}


def _one(inputs, port, kind):
    entries = inputs.get(port, [])
    if len(entries) != 1 or entries[0]["kind"] != kind:
        raise ValidationError(f"Connect exactly one {kind} to {port}")
    return entries[0]["value"]


def _result(run):
    return _artifact("research-result", run), {
        "action": run["action"],
        "result": run["result"],
        "warnings": run.get("warnings", []),
    }


def _kernel_settings(node, ctx, defaults):
    """Node configuration controls the specific kernel, not a template ID."""
    # Explicit node parameters take precedence. Legacy project settings remain
    # fallbacks for imported hand-built graphs with absent node parameters.
    return {**ctx["settings"],
            **{k: node["params"].get(k, ctx["settings"].get(k, v)) for k, v in defaults.items()}}


def _project_from_routes(ctx, routes):
    """Project only endpoint IDs carried by connected route artifacts.

    Native per-UE RF links provide the wired topology, not channel values to
    the Nazar model. That independent MU channel model computes its own
    simultaneous interference and precoders using just these geometries.
    """
    by_id = {n["id"]: n for n in ctx["nodes"]}
    if not routes:
        raise ValidationError("Connect at least one AP → RIS endpoint route")
    first = routes[0]
    if len(first) < 2 or any(route[:2] != first[:2] for route in routes):
        raise ValidationError("Research routes must share exactly one AP and RIS")
    ids = list(first[:2]) + [route[-1] for route in routes if len(route) == 3]
    if len(ids) != len(set(ids)):
        raise ValidationError("Research routes must use distinct endpoints")
    try:
        nodes = [deepcopy(by_id[i]) for i in ids]
    except KeyError as exc:
        raise ValidationError("Connected route references an unknown endpoint") from exc
    if [n["type"] for n in nodes] != ["ap", "ris"] + ["ue"] * (len(nodes) - 2):
        raise ValidationError("Expected AP → RIS → UE research route geometry")
    return {"nodes": nodes, "edges": [], "settings": deepcopy(ctx["settings"]),
            "selection": {"ap": nodes[0]["name"], "ris": nodes[1]["name"]}}


def _multiuser_scene(node, inputs, ctx):
    entries = inputs.get("sensor-in", [])
    if not 2 <= len(entries) <= 8:
        raise ValidationError("Multiuser scene requires 2–8 connected UE outputs")
    routes = []
    for entry in entries:
        if entry["kind"] != "rf-metrics":
            raise ValidationError("Multiuser scene expects native UE route outputs")
        links = entry["value"]["links"]
        if len(links) != 1 or len(links[0]["route"]) != 3:
            raise ValidationError("Each connected UE requires one AP → RIS → UE route")
        routes.append(links[0]["route"])
    projected = _project_from_routes(ctx, routes)
    # Deterministic ordering comes from graph source IDs, not visual positions.
    return _artifact("multiuser-geometry", projected), {
        "ap": projected["selection"]["ap"], "ris": projected["selection"]["ris"],
        "users": [n["name"] for n in projected["nodes"][2:]],
        "model_scope": "Wired geometry only; downstream MU models compute their own channel, not native per-link SNR.",
    }


def _multiuser_channel(node, inputs, ctx):
    from app.studio_nazar2025 import evaluate_nazar_channel
    scene = _one(inputs, "sensor-in", "multiuser-geometry")
    ap, ris, *users = scene["nodes"]
    # Nazar equation audit intentionally pins published M=8, N=100, U=5.
    from app.studio import _number
    side = _number(ris["params"], ["arraySize", "N"], 10, 2, 32, integer=True)
    if side != 10 or len(users) != 5:
        raise ValidationError("Nazar channel audit requires a 10×10 RIS and five connected users")
    pos = lambda n: [n["x"], n["y"], n["z"]]
    return _result(evaluate_nazar_channel(
        {"settings": _kernel_settings(node, ctx, CHANNEL_DEFAULTS)},
        (pos(ap), pos(ris), [pos(n) for n in users])))


def _multiuser_gnn(node, inputs, ctx):
    from app.studio_nazar_gnn import evaluate_nazar_gnn
    scene = _one(inputs, "sensor-in", "multiuser-geometry")
    settings = _kernel_settings(node, ctx, GNN_DEFAULTS)
    return _result(evaluate_nazar_gnn({**scene, "settings": settings}))


def _dataset(node, inputs, ctx):
    from app.studio import _choice, _number
    mode = _choice(node["params"], "mode", "deepsense", {"deepsense", "jrdb", "temporal-beam"})
    raw = ctx["data"].get("dataset")
    prepared, metadata = None, {}
    if mode == "deepsense":
        from app.studio_deepsense import _read_dataset
        if raw is not None:
            prepared = _read_dataset(raw)
            metadata = {"angles_supplied": raw.get("angles_rad") is not None, "input_sha256": prepared[1],
                        "source_kind": prepared[4], "sample_count": sum(map(len, prepared[0].values()))}
    elif mode == "jrdb":
        from app.studio_jrdb import _parse_dataset, _dataset_metadata
        if raw is not None:
            frames, partitions = _parse_dataset(raw)
            # Sets are sorted for JSON evidence; the evaluator only needs
            # lengths and sorted sequence identifiers.
            prepared = (frames, {k: sorted(v) for k, v in partitions.items()})
            metadata = {**_dataset_metadata(raw), "frame_count": len(frames)}
    else:
        from app.studio_zakeri2026 import _import, _synthetic, threadpool_limits, nullcontext
        seed = _number(node["params"], "zakeriSeed", ctx["settings"].get("zakeriSeed", 42), 0, 2**32-1, integer=True)
        # Preserve the original deterministic numeric thread policy during
        # dataset generation (beam labels use dense matrix products).
        with (threadpool_limits(limits=1, user_api="blas") if threadpool_limits else nullcontext()):
            prepared = _import(raw) if raw is not None else _synthetic(seed)
        metadata = {**prepared[1], "seed": seed,
                    "windows": {k: len(v[0]) for k, v in prepared[0].items()}}
    # The typed artifact really carries the parsed arrays; downstream models
    # neither re-read the project attachment nor infer data from the slug.
    return _artifact("research-dataset", {"mode": mode, "prepared": prepared, "metadata": metadata}), {
        "mode": mode, "available": prepared is not None, **metadata,
    }


def _beam_ranking(node, inputs, ctx):
    from app.studio import _choice
    dataset = _one(inputs, "sensor-in", "research-dataset")
    mode = _choice(node["params"], "mode", "knn-current", {"knn-current", "distillation"})
    if mode == "knn-current":
        if dataset["mode"] != "deepsense":
            raise ValidationError("Current-frame kNN requires the DeepSense dataset mode")
        from app.studio_deepsense import evaluate_deepsense
        return _result(evaluate_deepsense(dataset["prepared"], angles_supplied=dataset["metadata"].get("angles_supplied", False)))
    if dataset["mode"] != "temporal-beam" or dataset["prepared"] is None:
        raise ValidationError("Distillation requires a connected chronological temporal-beam dataset")
    from app.studio_zakeri2026 import evaluate_zakeri_kd
    return _result(evaluate_zakeri_kd({"settings": _kernel_settings(node, ctx, KD_DEFAULTS)}, prepared=dataset["prepared"]))


def _pedestrian(node, inputs, ctx):
    from app.studio_jrdb import evaluate_jrdb_human
    dataset = _one(inputs, "sensor-in", "research-dataset")
    if dataset["mode"] != "jrdb":
        raise ValidationError("Pedestrian phase evaluation requires JRDB dataset mode")
    route = _one(inputs, "rf-in", "wireless-route")
    if len(route["route"]) != 2:
        raise ValidationError("Fixed-panel phase evaluation requires wired AP → RIS geometry")
    projected = _project_from_routes(ctx, [route["route"]])
    frames, partitions = dataset["prepared"] if dataset["prepared"] is not None else (None, None)
    return _result(evaluate_jrdb_human(projected, frames, partitions, dataset["metadata"]))


HANDLERS = {
    "multiuser-scene": _multiuser_scene,
    "multiuser-channel": _multiuser_channel,
    "multiuser-gnn": _multiuser_gnn,
    "research-dataset": _dataset,
    "beam-ranking-model": _beam_ranking,
    "pedestrian-phase-model": _pedestrian,
}


def _new(ident, kind, dx, dy, params=None):
    return {"id": ident, "name": ident, "type": kind, "x": 0, "y": 0, "z": 0,
            "dx": dx, "dy": dy, "params": dict(params or {})}


def _edge(source, target, domain="sensor"):
    return {"id": f"{source}-{target}-{domain}", "source": source, "target": target,
            "sourceHandle": f"{domain}-out", "targetHandle": f"{domain}-in"}


def _settings_for(project, defaults):
    return {k: project["settings"].get(k, v) for k, v in defaults.items()}


def migrate(project, action):
    """Construct a graph by algorithm contract, not the reference/template ID."""
    p = deepcopy(project)
    original_nodes, original_edges = p["nodes"], p["edges"]
    if action in {"nazar-channel", "nazar-gnn"}:
        p["nodes"] = [n for n in original_nodes if n["type"] in {"ap", "ris", "ue"}]
        ids = {n["id"] for n in p["nodes"]}
        p["edges"] = [e for e in original_edges if e["source"] in ids and e["target"] in ids]
        user_ids = [n["id"] for n in p["nodes"] if n["type"] == "ue"]
        model = "multiuser-channel" if action == "nazar-channel" else "multiuser-gnn"
        defaults = CHANNEL_DEFAULTS if action == "nazar-channel" else GNN_DEFAULTS
        p["nodes"] += [_new("SCENE1", "multiuser-scene", 780, 180),
                       _new("MODEL1", model, 1040, 180, _settings_for(p, defaults))]
        p["edges"] += [_edge(ue, "SCENE1") for ue in user_ids] + [_edge("SCENE1", "MODEL1")]
    elif action in {"deepsense", "zakeri-kd"}:
        # These experiments are V2I beam ID ranking on measured or explicitly
        # simulated observations, not native RIS propagation. Remove the
        # decorative radio/sensor controls that did not contribute numerically.
        source_mode = "deepsense" if action == "deepsense" else "temporal-beam"
        ranking_mode = "knn-current" if action == "deepsense" else "distillation"
        source = {"mode": source_mode}
        params = {"mode": ranking_mode}
        if action == "zakeri-kd":
            source["zakeriSeed"] = p["settings"].get("zakeriSeed", 42)
            params.update(_settings_for(p, KD_DEFAULTS))
        p["nodes"] = [_new("DATA1", "research-dataset", 80, 180, source),
                      _new("MODEL1", "beam-ranking-model", 360, 180, params)]
        p["edges"] = [_edge("DATA1", "MODEL1")]
        p["selection"] = {"ap": "", "ris": "", "ue": ""}
    elif action == "jrdb-human":
        # Fixed AP/RIS panel is the physical model; target positions come from
        # held-out detections, not the editable but unused dummy UE marker.
        p["nodes"] = [n for n in original_nodes if n["type"] in {"ap", "ris"}]
        ids = {n["id"] for n in p["nodes"]}
        p["edges"] = [e for e in original_edges if e["source"] in ids and e["target"] in ids]
        ris = next(n for n in p["nodes"] if n["type"] == "ris")
        p["nodes"] += [_new("DATA1", "research-dataset", 160, 420, {"mode": "jrdb"}),
                       _new("MODEL1", "pedestrian-phase-model", 520, 240)]
        p["edges"] += [_edge("DATA1", "MODEL1"), _edge(ris["id"], "MODEL1", "rf")]
        p["selection"] = {"ue": "", **{n["type"]: n["name"] for n in p["nodes"] if n["type"] in {"ap", "ris"}}}
    else:
        raise ValidationError(f"Unsupported migrated study: {action}")
    return p, "MODEL1"

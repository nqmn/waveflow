"""End-to-end tests for the actual component graph, not paper replay aliases."""
from copy import deepcopy
import json

import pytest

pytest.importorskip("flask")
from app.studio import run_project
from app.studio_graph import PORTS, MAX_NODES, register_research_components, _RESEARCH_HANDLERS
from app.studio_templates import get_legacy_template
from app.validators import ValidationError
from web_auth_helpers import test_app as create_app, signed_client


def node(ident, kind, x=0, y=0, z=0, **params):
    return {"id": ident, "name": ident, "type": kind,
            "x": x, "y": y, "z": z, "params": params}


def edge(src, dst, domain="rf", target_domain=None, suffix=""):
    return {"id": f"{src}-{dst}-{domain}{suffix}", "source": src, "target": dst,
            "sourceHandle": domain + "-out", "targetHandle": (target_domain or domain) + "-in"}


def project(nodes, edges, **extra):
    return {"version": 1, "name": "Graph integration", "action": "graph-run",
            "nodes": nodes, "edges": edges, "settings": {"engine": "lightris", "seed": 42},
            **extra}


def rf_project():
    return project(
        [node("A", "ap", 0, 2, 1, freqGHz=5.8, powerDbm=20, bandwidthMHz=20),
         node("R", "ris", 5, 2, 1, arraySize=8, bits=2, maxAngle=90),
         node("U", "ue", 8, 8, 1)],
        [edge("A", "R"), edge("R", "U")],
        selection={"ap": "A", "ris": "R", "ue": "U"},
    )


def records(result):
    return {n["id"]: n for n in result["graph"]["nodes"]}


def test_registry_covers_every_catalog_type():
    from app.studio_graph_rf import HANDLERS as rf
    from app.studio_graph_sensors import HANDLERS as sensor
    from app.studio_graph_ml import HANDLERS as ml
    register_research_components()
    assert set(PORTS) == set(rf) | set(sensor) | set(ml) | set(_RESEARCH_HANDLERS)
    assert len(PORTS) == len(rf) + len(sensor) + len(ml) + len(_RESEARCH_HANDLERS)


def test_auth_api_cli_order_fingerprint_and_no_project_mutation():
    p = rf_project()
    client = signed_client(create_app())
    a = client.post("/studio/api/run", json=p)
    assert a.status_code == 200, a.get_json()
    result = a.get_json()
    assert result["graph"]["schema"] == "waveflow-component-graph-v1"
    assert result["graph"]["order"] == ["A", "R", "U"]
    assert result["result"]["edges"] == 2
    assert all(e["artifact_kind"] for e in result["graph"]["edges"])
    assert records(result)["U"]["outputs"]["sensor-out"]["kind"] == "rf-metrics"

    shuffled = deepcopy(p)
    shuffled["nodes"].reverse()
    shuffled["edges"].reverse()
    shuffled["nodes"][0]["dx"] = 99
    shuffled["nodes"][0]["dy"] = 90
    before = deepcopy(shuffled)
    second = run_project(shuffled)
    assert shuffled == before
    assert second["result"]["graph_sha256"] == result["result"]["graph_sha256"]
    assert second["graph"]["order"] == result["graph"]["order"]
    cli = client.post("/studio/api/cli", json={**p, "command": "graph-run"})
    assert cli.status_code == 200, cli.get_json()
    assert cli.get_json()["result"]["graph_sha256"] == result["result"]["graph_sha256"]
    assert "executed_nodes" in cli.get_json()["output"]


@pytest.mark.parametrize("mutate,pattern", [
    (lambda p: p["edges"].append(deepcopy(p["edges"][0])), "unique"),
    (lambda p: p["edges"][0].update(sourceHandle="control-out"), "Incompatible"),
    (lambda p: p["edges"].pop(), "Required input"),
    (lambda p: p["edges"][0].pop("sourceHandle"), "explicit"),
    (lambda p: p["settings"].update(seed=float("nan")), "finite JSON"),
    (lambda p: p["nodes"].extend(node(f"extra{i}", "human") for i in range(MAX_NODES)), "1–48"),
])
def test_preflight_rejects_invalid_graphs(mutate, pattern):
    p = rf_project()
    mutate(p)
    with pytest.raises(ValidationError, match=pattern):
        run_project(p)


def test_cross_domain_cycle_rejected_without_execution():
    p = rf_project()
    p["nodes"] += [node("F", "features", method="none"),
                   node("M", "ml-predictor", mode="train"), node("C", "controller")]
    p["edges"] += [edge("U", "F", "sensor"), edge("F", "M", "ml"),
                   edge("M", "C", "control"), edge("C", "R", "control")]
    with pytest.raises(ValidationError, match="cycle"):
        run_project(p)


def test_fanin_not_silently_overwritten():
    p = rf_project()
    p["nodes"].append(node("A2", "ap", 2, 2))
    p["edges"].append(edge("A2", "R"))
    with pytest.raises(ValidationError, match="only one input"):
        run_project(p)


def test_wrong_artifact_kind_rejected_even_if_port_domain_matches():
    p = project([node("A", "rf-source"), node("R", "ris"), node("U", "ue")],
                [edge("A", "R"), edge("R", "U")])
    with pytest.raises(ValidationError, match="Component R"):
        run_project(p)


def test_multiple_independent_components_and_wired_control():
    p = rf_project()
    p["nodes"] += [node("B", "codebook", startDeg=-60, stopDeg=60, stepDeg=30),
                   node("P", "phase-controller", mode="codebook", beamIndex=3),
                   node("MET", "rf-metrics"),
                   node("S", "rf-source", freqGHz=5.8, powerDbm=-20),
                   node("L", "amp", gainDb=15, noiseFigureDb=2),
                   node("F", "filter", gainDb=-2, noiseFigureDb=2),
                   node("AT", "attenuator", gainDb=-3, noiseFigureDb=3),
                   node("RX", "rf-receiver")]
    p["edges"] += [edge("B", "P", "control"), edge("P", "R", "control"),
                   edge("U", "MET", "sensor"), edge("S", "L"), edge("L", "F"),
                   edge("F", "AT"), edge("AT", "RX"), edge("RX", "MET", "sensor")]
    r = run_project(p)
    by_id = records(r)
    assert r["result"]["executed_nodes"] == len(p["nodes"])
    assert by_id["P"]["outputs"]["control-out"]["value"]["azimuth_deg"] == pytest.approx(30)
    assert by_id["RX"]["outputs"]["sensor-out"]["kind"] == "rf-cascade"
    assert by_id["MET"]["outputs"]["sensor-out"]["kind"] == "dataset"


# These frozen project configurations exercise the same general graph blocks.
# A graph result is not a replacement for the paper-specific or dynamic checks.
RF_AND_CSI = [
    "01-single-ris", "02-phase-quantization", "03-multi-ris-selection",
    "04-cooperative-multi-ris", "05-lidar-human", "06-dynamic-tracking",
    "07-ml-beamforming", "08-simris-published", "09-johari-2025",
    "10-liu-2024", "11-vordonis-2025", "18-csi-basic", "19-csi-mobility",
    "20-csi-multi-ris", "21-csi-lidar", "22-csi-predictive-beam",
]


@pytest.mark.parametrize("slug", RF_AND_CSI)
def test_reference_project_generic_component_execution(slug):
    frozen = get_legacy_template(slug)["project"]
    before = deepcopy(frozen)
    result = run_project({**frozen, "action": "graph-run"})
    assert frozen == before
    assert result["result"]["executed_nodes"] == len(frozen["nodes"])
    assert result["result"]["edges"] == len(frozen["edges"])
    assert set(result["graph"]["order"]) == {n["id"] for n in frozen["nodes"]}
    assert any(n["type"] == "ue" for n in result["graph"]["nodes"])
    if slug.startswith(("18", "19", "20", "21", "22")):
        prediction = next(n for n in result["graph"]["nodes"] if n["type"] == "ml-predictor")
        value = prediction["outputs"]["control-out"]["value"]
        assert value["result"]["predicted_rows"] > 0
        assert value["result"]["train_rows"] > 0
        assert value["artifacts"]["model"]
        assert value["result"]["split_strategy"] in {"csi-trajectory", "csi-chronological-purged", "csi-trajectory-holdout", "csi-group-holdout"}


def test_sigma_component_variant_requires_explicit_synthetic_association():
    original = get_legacy_template("16-sigma-isac")["project"]
    frozen = deepcopy(original)
    with pytest.raises(ValidationError, match="explicit known-target association"):
        run_project({**original, "action": "graph-run"})
    edited = deepcopy(original)
    next(n for n in edited["nodes"] if n["type"] == "lidar")["params"]["association"] = "known-target"
    r = run_project({**edited, "action": "graph-run"})
    assert r["result"]["executed_nodes"] == len(edited["nodes"])
    assert original == frozen
    assert records(r)["CTL1"]["outputs"]["control-out"]["kind"] == "beam-command"


SPECIALIZED = [
    "12-nazar-channel", "13-nazar-gnn", "14-deepsense-lidar", "15-zakeri-kd", "17-jrdb-human",
]


@pytest.mark.parametrize("slug", SPECIALIZED)
def test_specialized_reference_rf_subgraphs_and_explicit_model_boundary(slug):
    """Exercise generic RF blocks without replacing the paper-specific numerical method."""
    frozen = get_legacy_template(slug)["project"]
    before = deepcopy(frozen)
    with pytest.raises(ValidationError, match="specific to its reference experiment"):
        run_project({**frozen, "action": "graph-run"})
    native = deepcopy(frozen)
    native["nodes"] = [n for n in native["nodes"] if n["type"] in {"ap", "ris", "ue", "wall"}]
    ids = {n["id"] for n in native["nodes"]}
    native["edges"] = [e for e in native["edges"] if e["source"] in ids and e["target"] in ids]
    r = run_project({**native, "action": "graph-run"})
    assert r["result"]["executed_nodes"] == len(ids)
    assert all(n["outputs"]["sensor-out"]["kind"] == "rf-metrics"
               for n in r["graph"]["nodes"] if n["type"] == "ue")
    assert frozen == before

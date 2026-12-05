"""Integration of finite baseband frames with graph, temporal, study and API."""
from copy import deepcopy
import json
import math

import pytest
pytest.importorskip("flask")
from app.studio import run_project
from app.studio_graph import component_types
from app.validators import ValidationError
from web_auth_helpers import test_app as create_app, signed_client


def node(ident, kind, xyz=(0, 0, 1), **params):
    return {"id": ident, "name": ident, "type": kind, "params": params,
            **dict(zip(("x", "y", "z"), xyz))}


def edge(a, b, domain="iq", out=None, inp=None):
    return {"id": f"{a}-{b}-{domain}", "source": a, "target": b,
            "sourceHandle": out or domain + "-out", "targetHandle": inp or domain + "-in"}


def direct():
    return {"action": "graph-run", "nodes": [
        node("TX", "iq-tx", powerDbm=20, freqGHz=5.8),
        node("PATH", "iq-channel", receiverId="RX"),
        node("RX", "iq-rx", (4, 0, 1))],
        "edges": [edge("TX", "PATH"), edge("PATH", "RX"),
                  edge("TX", "RX", "ref")], "settings": {"seed": 42}}


def records(response):
    return {n["id"]: n for n in response["graph"]["nodes"]}


def test_graph_registry_direct_pilot_analytic_and_replay():
    assert {"iq-tx", "iq-channel", "iq-ris", "iq-combine", "iq-gain",
            "iq-filter", "iq-noise", "iq-rx"} <= component_types()
    p = direct()
    original = deepcopy(p)
    run = run_project(p)
    assert p == original and run_project(p) == run
    reversed_graph = {**p, "nodes": p["nodes"][::-1], "edges": p["edges"][::-1]}
    assert run_project(reversed_graph) == run
    r = records(run)
    expected = 3e8 / (4 * math.pi * 5.8e9 * 4)
    h = r["RX"]["outputs"]["sensor-out"]["value"]["estimated_csi"][0]
    actual = complex(h["real"], h["imag"])
    assert abs(actual) == pytest.approx(expected)
    assert actual == pytest.approx(expected * complex(
        math.cos(-2 * math.pi * 5.8e9 * 4 / 3e8),
        math.sin(-2 * math.pi * 5.8e9 * 4 / 3e8)))
    assert r["RX"]["summary"]["ber"] == 0
    assert r["RX"]["summary"]["evm_rms"] < 1e-12
    assert r["RX"]["summary"]["received_power_dbm"] == pytest.approx(20 + 20 * math.log10(expected))
    assert {e["domain"] for e in run["graph"]["edges"]} == {"iq", "reference"}
    json.dumps(run, allow_nan=False)


def test_reference_domain_and_required_pilot_are_enforced():
    p = direct()
    p["edges"] = p["edges"][:-1]
    with pytest.raises(ValidationError, match="Required input RX.ref-in"):
        run_project(p)
    p["edges"].append(edge("TX", "RX", "wrong", "iq-out", "ref-in"))
    with pytest.raises(ValidationError, match="Incompatible graph connection"):
        run_project(p)


def test_iq_rx_motion_recomputes_geometry_and_pilot_csi_at_each_tick():
    p = direct()
    p.update(action="temporal-run", temporal_config={"steps": 3, "dt_s": .5,
             "velocities_m_s": {"RX": [4, 0, 0]}})
    ticks = run_project(p)["temporal"]["ticks"]
    assert [t["positions_m"]["RX"][0] for t in ticks] == [4, 6, 8]
    powers = []
    for tick in ticks:
        r = records(tick)
        powers.append(r["RX"]["summary"]["received_power_dbm"])
        assert r["RX"]["summary"]["ber"] == 0
    assert powers[0] - powers[-1] == pytest.approx(20 * math.log10(2))


def test_iq_study_power_sweep_and_seed_replay():
    p = direct()
    p.update(action="experiment-run", experiment_config={
        "action": "graph-run", "seeds": [42, 43],
        "factors": [{"node_id": "TX", "field": "params.powerDbm", "values": [10, 20]}],
        "metrics": [{"name": "rx_power_dbm", "node_id": "RX", "path": ["summary", "received_power_dbm"]}]})
    result = run_project(p)
    assert result == run_project(p)
    assert result["result"]["runs"] == 4
    a, b = [s["metrics"]["rx_power_dbm"]["mean"] for s in result["experiment"]["summaries"]]
    assert b - a == pytest.approx(10)


def test_iq_api_cli_complex_json_parity():
    p = direct()
    client = signed_client(create_app())
    run = client.post("/studio/api/run", json=p)
    assert run.status_code == 200, run.get_json()
    cli = client.post("/studio/api/cli", json={**p, "command": "graph-run"})
    assert cli.status_code == 200, cli.get_json()
    assert cli.get_json()["graph"] == run.get_json()["graph"]
    assert cli.get_json()["result"] == run.get_json()["result"]

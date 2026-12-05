"""Real-engine regression tests for Studio's snapshot-based HTTP interface."""
from copy import deepcopy
import math
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("flask")
from web_auth_helpers import test_app as create_app, signed_client
from controller import RISController
from core import RISNetwork


@pytest.fixture
def client():
    return signed_client(create_app())


@pytest.fixture
def project():
    return {
        "nodes": [
            {"id": "ap-1", "type": "ap", "name": "AP1", "x": 0, "y": 2, "z": 0,
             "params": {"freqGHz": 5.8, "powerDbm": 20, "bandwidthMHz": 20}},
            {"id": "ris-1", "type": "ris", "name": "RIS1", "x": 5, "y": 2, "z": 0,
             "params": {"arraySize": 8, "bits": 2, "maxAngle": 90}},
            {"id": "ue-1", "type": "ue", "name": "UE1", "x": 8, "y": 8, "z": 0,
             "params": {}},
        ],
        "edges": [],
        "settings": {"seed": 19, "engine": "lightris", "sweepAlgorithm": "coarse-fine", "fov": 90, "step": 30},
        "selection": {"ap": "ap-1", "ris": "ris-1", "ue": "ue-1"},
    }


def _run(client, project, action):
    response = client.post("/studio/api/run", json={**project, "action": action})
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def test_studio_connect_matches_native_engine_and_phase_grid(client, project):
    data = _run(client, project, "connect")
    net = RISNetwork(enable_messaging=False, use_get_snr=False)
    net.add_ap("AP1", 0, 2, 0, power_dBm=20, freq=5.8e9, bandwidth_MHz=20,
               antenna_gain_dBi=3, noise_figure_dB=6)
    net.add_ris("RIS1", 5, 2, 0, N=8, bits=2, freq=5.8e9, max_angle_deg=90, normal_angle_deg=0)
    net.add_ue("UE1", 8, 8, 0, antenna_gain_dBi=3, noise_figure_dB=6)
    net.set_controller(RISController(net, net.environment))
    native = net.connect("AP1", "RIS1", "UE1", channel_model="lightris", seed=19,
                         use_get_snr=False, environment="indoor", scenario=1)
    for key in ("snr_dB", "pwr_dBm"):
        assert data["result"][key] == pytest.approx(native[key])
    assert data["result"]["channel_model_used"] == "lightris"
    assert data["phases"]["bits"] == 2
    grid = np.asarray(data["phases"]["phase_grid"]["quantized_deg"])
    assert grid.shape == (8, 8)
    assert np.allclose(np.mod(grid, 90), 0)


def test_studio_snapshots_repeat_and_restore_rng(client, project):
    np.random.seed(1234)
    before = np.random.get_state()
    first = _run(client, project, "connect")
    modified = deepcopy(project)
    modified["nodes"][2]["x"] += 3
    second = _run(client, modified, "connect")
    third = _run(client, project, "connect")
    assert first["result"]["snr_dB"] != second["result"]["snr_dB"]
    assert third == first
    after = np.random.get_state()
    assert before[0] == after[0]
    np.testing.assert_array_equal(before[1], after[1])
    assert before[2:] == after[2:]


def test_studio_engine_selection_reports_fallback(client, project):
    project["settings"]["engine"] = "simris"
    data = _run(client, project, "connect")["result"]
    assert data["channel_model_requested"] == "simris"
    assert data["channel_model_used"] == "simris"
    assert data["channel_model_fallback_reason"] is None
    # Explicit beam steering is unsupported by the current SimRIS connect path.
    project["settings"]["beamAngle"] = 40
    fallback = _run(client, project, "connect")["result"]
    assert fallback["channel_model_used"] == "lightris"
    assert fallback["channel_model_fallback_reason"]


def test_studio_direct_accounts_for_wall_attenuation(client, project):
    clear = _run(client, project, "direct")["result"]
    project["nodes"].append({"id": "wall", "type": "wall", "name": "W1", "x": 4, "y": 0, "z": 0,
                             "params": {"endX": 4, "endY": 10, "attenuationDb": 20}})
    blocked = _run(client, project, "direct")["result"]
    assert clear["line_of_sight"] is True
    assert blocked["line_of_sight"] is False
    assert clear["pwr_dBm"] - blocked["pwr_dBm"] == pytest.approx(20)


@pytest.mark.parametrize("algorithm", ["linear", "coarse-fine", "hierarchical"])
def test_studio_sweep_returns_native_trace(client, project, algorithm):
    project["settings"]["sweepAlgorithm"] = algorithm
    data = _run(client, project, "sweep")
    assert data["result"]["algorithm"] == algorithm
    assert data["result"]["angle_reference"] == "local codebook"
    assert data["result"]["channel_model_used"] == "lightris"
    assert data["trace"]
    best = max(row["snr_dB"] for row in data["trace"] if row["snr_dB"] is not None)
    assert data["result"]["best_snr_dB"] == pytest.approx(best)
    assert all(row["stage"] in ("coarse", "fine") for row in data["trace"])


def test_studio_sweep_reports_actual_fallback_engine(client, project):
    project["settings"].update(engine="simris", sweepAlgorithm="linear")
    result = _run(client, project, "sweep")["result"]
    assert result["channel_model_requested"] == "simris"
    assert result["channel_model_used"] == "lightris"
    assert result["channel_model_fallback_reason"]


def test_studio_paths_and_waveform_model_label(client, project):
    paths = _run(client, project, "paths")
    assert isinstance(paths["paths"], list)
    assert paths["result"]["paths"] == paths["paths"]
    assert paths["warnings"]
    data = _run(client, project, "waveform")
    instruments = data["instruments"]
    assert instruments["source"] == "OFDM TX source"
    assert instruments["time"] and len(instruments["spectrum"]) == len(instruments["time"])
    assert 0 < len(instruments["constellation"]) <= 224
    assert all(math.isfinite(point["i"]) and math.isfinite(point["q"]) for point in instruments["time"])
    assert max(point["power_dB"] for point in instruments["spectrum"]) == pytest.approx(0)
    assert "not RX" in data["warnings"][0]


def test_studio_cascade_skrf_and_friis(client):
    pytest.importorskip("skrf")
    nodes = [{"id": n, "name": n, "type": kind, "params": params}
             for n, kind, params in [("src", "rf-source", {"freqGHz": 5.8, "powerDbm": -30}),
                                     ("amp", "amp", {"gainDb": 15, "noiseFigureDb": 3}),
                                     ("pad", "attenuator", {"lossDb": 3}),
                                     ("rx", "rf-receiver", {})]]
    edges = [{"source": a, "target": b, "sourceHandle": "rf-out", "targetHandle": "rf-in"}
             for a, b in [("src", "amp"), ("amp", "pad"), ("pad", "rx")]]
    result = _run(client, {"nodes": nodes, "edges": edges}, "cascade")["result"]
    assert result["engine"] == "scikit-rf"
    assert result["gain_dB"] == pytest.approx(12)
    assert result["pwr_dBm"] == pytest.approx(-18)
    assert result["noise_figure_dB"] == pytest.approx(10 * math.log10(10**0.3 + (10**0.3-1)/10**1.5))
    assert len(result["stages"]) == 2
    response = client.post("/studio/api/run", json={"action": "cascade", "nodes": nodes, "edges": edges[:-1]})
    assert response.status_code == 400


def test_studio_invalid_payloads_are_rejected(client, project):
    for field, value in [("action", "shell"), ("nodes", None), ("settings", {"engine": "unknown"}),
                         ("edges", [{"source": "ap-1", "target": "missing"}]),
                         ("selection", {"ap": "unknown"})]:
        response = client.post("/studio/api/run", json={**project, "action": "connect", field: value})
        assert response.status_code == 400
        assert response.get_json()["error"]
    project["nodes"][1]["params"]["arraySize"] = 10000
    assert client.post("/studio/api/run", json={**project, "action": "connect"}).status_code == 400


def test_studio_cli_allowlist_and_results(client, project):
    status = client.post("/studio/api/cli", json={**project, "command": "status"}).get_json()
    assert "3 component(s)" in status["output"]
    help_text = client.post("/studio/api/cli", json={"command": "help"}).get_json()["output"]
    assert "does not execute OS commands" in help_text
    data = client.post("/studio/api/cli", json={**project, "command": "connect AP1 RIS1 UE1"}).get_json()
    assert data["result"] == _run(client, project, "connect")["result"]
    assert "snr_dB" in data["output"]
    assert data["phases"]
    assert data["selection"] == {"ap": "AP1", "ris": "RIS1", "ue": "UE1"}
    alternate = deepcopy(project)
    alternate["nodes"].append({"id": "ue-2", "type": "ue", "name": "UE2", "x": 7, "y": 7, "params": {}})
    other = client.post("/studio/api/cli", json={**alternate, "command": "connect AP1 RIS1 UE2"}).get_json()
    assert other["selection"]["ue"] == "UE2"
    for command in ("rm -rf /", "cat /etc/passwd", "connect AP1 RIS1 UE1; ls", "connect 'unterminated"):
        response = client.post("/studio/api/cli", json={**project, "command": command})
        assert response.status_code == 400
        assert response.get_json()["error"]


def test_studio_topology_validation_in_any_visual_node_order(client, project):
    project["nodes"].reverse()
    result = _run(client, project, "validate")["result"]
    assert result["valid"] is True
    assert result["num_nodes"] == 3


def test_studio_route_keeps_legacy_route(client):
    assert client.get("/").status_code == 200
    path = Path(__file__).resolve().parents[1] / "app" / "static" / "studio" / "index.html"
    for route in ("/studio", "/studio/"):
        assert client.get(route).status_code == (200 if path.is_file() else 503)

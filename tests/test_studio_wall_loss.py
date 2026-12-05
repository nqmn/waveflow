"""Wall penetration regression for Studio's actual LightRIS API."""
from copy import deepcopy

import pytest

pytest.importorskip("flask")
from web_auth_helpers import test_app as create_app, signed_client
from core import RISNetwork


@pytest.fixture
def project():
    return {
        "nodes": [
            {"id": "AP", "name": "AP", "type": "ap", "x": 0, "y": 2, "params": {}},
            {"id": "RIS", "name": "RIS", "type": "ris", "x": 5, "y": 2, "params": {}},
            {"id": "UE", "name": "UE", "type": "ue", "x": 8, "y": 8, "params": {}},
        ],
        "settings": {"seed": 42, "engine": "lightris", "fov": 60, "step": 30},
        "selection": {"ap": "AP", "ris": "RIS", "ue": "UE"},
    }


def wall(name, x, y1, y2, loss):
    return {"id": name, "name": name, "type": "wall", "x": x, "y": y1,
            "params": {"endX": x, "endY": y2, "attenuationDb": loss}}


def run(client, project, action):
    r = client.post("/studio/api/run", json={**project, "action": action})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


@pytest.mark.parametrize("losses", [(0, 0), (11, 0), (0, 17), (11, 17)])
def test_connect_wall_accounting_and_phase_grid(project, losses):
    client = signed_client(create_app())
    clear = run(client, project, "connect")
    first, second = losses
    scene = deepcopy(project)
    if first:
        scene["nodes"].append(wall("W1", 2, 1, 3, first))
    if second:
        scene["nodes"].append(wall("W2", 7, 5, 7, second))
    # A wall crossing only the direct path must not affect the reflected path.
    scene["nodes"].append(wall("W3", 4, 4.5, 5.5, 40))
    result = run(client, scene, "connect")
    a, b = clear["result"], result["result"]
    total = first + second
    assert b["ap_ris_wall_loss_dB"] == first
    assert b["ris_ue_wall_loss_dB"] == second
    assert b["wall_loss_dB"] == total
    for metric in ("pwr_dBm", "rssi_dBm", "snr_dB"):
        assert a[metric] - b[metric] == pytest.approx(total)
    assert clear["phases"] == result["phases"]


@pytest.mark.parametrize("algorithm", ["linear", "coarse-fine", "hierarchical"])
def test_sweep_all_probes_get_same_wall_loss(project, algorithm):
    client = signed_client(create_app())
    project["settings"]["sweepAlgorithm"] = algorithm
    clear = run(client, project, "sweep")
    project["nodes"].extend([wall("W1", 2, 1, 3, 11), wall("W2", 7, 5, 7, 17)])
    blocked = run(client, project, "sweep")
    assert blocked["result"]["channel_model_used"] == "lightris"
    assert blocked["result"]["wall_loss_dB"] == 28
    assert blocked["result"]["best_angle_deg"] == clear["result"]["best_angle_deg"]
    assert len(blocked["trace"]) == len(clear["trace"]) > 0
    for a, b in zip(clear["trace"], blocked["trace"]):
        assert (a["stage"], a["angle_deg"]) == (b["stage"], b["angle_deg"])
        assert a["snr_dB"] - b["snr_dB"] == pytest.approx(28)


def test_simris_warning_and_wall_aware_fallback(project):
    client = signed_client(create_app())
    project["nodes"].append(wall("W1", 2, 1, 3, 11))
    project["settings"]["engine"] = "simris"
    simulated = run(client, project, "connect")
    assert simulated["result"]["channel_model_used"] == "simris"
    assert "does not apply" in simulated["warnings"][0]
    project["settings"]["beamAngle"] = 40
    fallback = run(client, project, "connect")
    assert fallback["result"]["channel_model_used"] == "lightris"
    assert fallback["result"]["channel_model_fallback_reason"]
    assert fallback["result"]["ap_ris_wall_loss_dB"] == 11
    assert not fallback.get("warnings")


def test_native_connect_manual_impairment_and_canvas_wall_are_distinct():
    net = RISNetwork(enable_messaging=False)
    net.add_ap("AP", 0, 2)
    net.add_ris("RIS", 5, 2, max_angle_deg=90)
    net.add_ue("UE", 8, 8)

    def connect():
        return net.connect("AP", "RIS", "UE", seed=42, channel_model="lightris")

    baseline = connect()
    net.set_impairments({"extra_path_loss_dB_ris": 5})
    net.add_wall((2, 1), (2, 3), 11)
    blocked = connect()
    assert blocked["wall_loss_dB"] == 11
    assert baseline["snr_dB"] - blocked["snr_dB"] == pytest.approx(16)
    assert baseline["pwr_dBm"] - blocked["pwr_dBm"] == pytest.approx(16)

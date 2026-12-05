"""Public API/CLI and explicit ML angle-to-native-RF bridge integration."""
from copy import deepcopy

import pytest
pytest.importorskip("flask")
pytest.importorskip("sklearn")
from web_auth_helpers import test_app as create_app, signed_client


def node(ident, kind, params=None, xyz=(0., 0., 0.)):
    return {"id": ident, "name": ident, "type": kind, "params": params or {},
            "x": xyz[0], "y": xyz[1], "z": xyz[2]}


def edge(source, target, domain):
    return {"id": source + "-" + target, "source": source, "target": target,
            "sourceHandle": domain + "-out", "targetHandle": domain + "-in"}


def project():
    return {
        "version": 1, "name": "Independent prediction test",
        "nodes": [
            node("DATA", "data-input"),
            node("FEATURES", "features", {"method": "standardize"}),
            node("PRED", "ml-predictor", {"task": "regression", "algorithm": "ridge",
                 "features": "x", "targets": "angle_deg", "testFraction": .25, "seed": 42}),
            node("OUTPUT", "prediction-output"),
            node("CTL", "controller", {"policy": "predicted-azimuth",
                                       "target": "angle_deg", "predictionRow": 0}),
            node("AP1", "ap", {"freqGHz": 5.8, "powerDbm": 20}, (0, 2, 0)),
            node("RIS1", "ris", {"freqGHz": 5.8, "arraySize": 8, "bits": 2}, (5, 2, 0)),
            node("UE1", "ue", {}, (8, 8, 0)),
        ],
        "edges": [edge("DATA", "FEATURES", "sensor"), edge("FEATURES", "PRED", "ml"),
                  edge("PRED", "OUTPUT", "control"), edge("PRED", "CTL", "control"),
                  edge("CTL", "RIS1", "control"), edge("AP1", "RIS1", "rf"),
                  edge("RIS1", "UE1", "rf")],
        "settings": {"engine": "lightris", "seed": 42},
        "dataset": {"schema": "waveflow-ml-v1", "columns": ["x", "angle_deg"],
                    "rows": [[float(i), 40. + i*.5] for i in range(60)]},
    }


@pytest.fixture
def client():
    return signed_client(create_app())


def post(client, project, action):
    r = client.post("/studio/api/run", json={**project, "action": action})
    assert not r.is_json or "error" not in r.json, r.json
    assert r.status_code == 200
    return r.json


def fitted(client):
    p = project()
    trained = post(client, p, "ml-train")
    p["predictor_model"] = trained["artifacts"]["model"]
    p["dataset"] = {"schema": "waveflow-ml-v1", "columns": ["x"], "rows": [[10.], [25.]]}
    return p, trained


def test_train_predict_and_cli_round_trip(client):
    p, trained = fitted(client)
    assert trained["result"]["test_rows"] > 0
    assert trained["artifacts"]["model"]["schema"] == "waveflow-predictor-v1"
    out = post(client, p, "ml-predict")
    assert out["result"]["predicted_rows"] == 2
    r = client.post("/studio/api/cli", json={**p, "command": "ml-predict"})
    assert r.status_code == 200, r.json
    assert r.json["rows"] == out["rows"]
    assert "ml-beam-evaluate" in client.post("/studio/api/cli", json={"command": "help"}).json["output"]


def test_predicted_angle_is_passed_to_real_native_engine(client):
    p, _ = fitted(client)
    out = post(client, p, "ml-beam-evaluate")
    observed = out["result"]
    assert out["action"] == "ml-beam-evaluate"
    value = out["rows"][0]["prediction"]
    if isinstance(value, list):
        value = value[0]
    assert observed["predicted_azimuth_deg"] == pytest.approx(value)
    assert observed["geometric_azimuth_deg"] == pytest.approx(63.4349488229)
    expected = post(client, {**p, "dataset": None, "predictor_model": None,
                    "settings": {**p["settings"], "beamAngle": observed["predicted_azimuth_deg"]},
                    "selection": {"ap": "AP1", "ris": "RIS1", "ue": "UE1"}}, "connect")
    assert observed["predicted_snr_dB"] == pytest.approx(expected["result"]["snr_dB"])
    assert observed["native_applied_angle_deg"] == pytest.approx(expected["result"]["beam_angle"])
    assert observed["snr_regret_dB"] == pytest.approx(observed["geometric_snr_dB"]-observed["predicted_snr_dB"])
    assert out["selection"] == {"ap": "AP1", "ris": "RIS1", "ue": "UE1"}


def test_wrong_rf_wiring_and_invalid_selected_row_rejected(client):
    p, _ = fitted(client)
    p["edges"] = [e for e in p["edges"] if e["source"] != "AP1"]
    r = client.post("/studio/api/run", json={**p, "action": "ml-beam-evaluate"})
    assert r.status_code == 400 and "RF path" in r.json["error"]
    p, _ = fitted(client)
    next(n for n in p["nodes"] if n["id"]=="CTL")["params"]["predictionRow"] = 20
    r = client.post("/studio/api/run", json={**p, "action": "ml-beam-evaluate"})
    assert r.status_code == 400


def test_classifier_is_not_interpreted_as_azimuth(client):
    p = project()
    pred = next(n for n in p["nodes"] if n["id"]=="PRED")
    pred["params"].update(task="classification", algorithm="decision-tree")
    p["dataset"]["rows"] = [[i, str(i%2)] for i in range(60)]
    r = client.post("/studio/api/run", json={**p, "action": "ml-train"})
    assert r.status_code == 400 and "regression" in r.json["error"]


def test_payload_cap_cannot_be_bypassed_by_unrelated_action(client):
    p = {"action":"validate", "template_id":"14-deepsense-lidar",
         "dataset":{"schema":"waveflow-ml-v1"}, "unused":"a"*1_010_000}
    assert client.post("/studio/api/run",json=p).status_code == 413
    assert client.post("/studio/api/run",json={"action":"ml-train","dataset":{},"unused":"x"*8_000_000}).status_code == 413

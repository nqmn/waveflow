import math

import pytest

pytest.importorskip("flask")
pytest.importorskip("sklearn")
from app import create_app
from app.studio import run_project
from app.validators import ValidationError


def config(ds, params):
    nodes=[{"id":n,"name":n,"type":t,"params":p}
           for n,t,p in [("DATA","data-input",{}),("FEAT","features",{"method":"standardize"}),
                         ("PRED","ml-predictor",params),("OUT","prediction-output",{})]]
    edges=[{"source":a,"target":b,"sourceHandle":k+"-out","targetHandle":l+"-in"}
           for a,b,k,l in [("DATA","FEAT","sensor","sensor"),("FEAT","PRED","ml","ml"),("PRED","OUT","control","control")]]
    return {"nodes":nodes,"edges":edges,"settings":{"seed":42},"action":"ml-train","dataset":ds}


def test_generator_browser_api_and_frozen_predictor_roundtrip():
    c=create_app().test_client()
    params={"action":"csi-dataset","settings":{"seed":42},"csi":{"steps":45,"horizon":3}}
    rr=c.post("/studio/api/run",json=params)
    assert rr.status_code==200,rr.json
    b=rr.json["artifacts"];ds=b["dataset"]
    assert ds["schema"]=="waveflow-ml-v1"
    assert len(ds["rows"])==32*(45-4-3+1)
    assert run_project(params)["artifacts"]["dataset"]==ds
    cli=c.post("/studio/api/cli",json={"command":"csi-dataset","settings":{"seed":42}})
    assert cli.status_code==200 and cli.json["artifacts"]["dataset"]["schema"]=="waveflow-ml-v1"
    # No future or group ID in features; all observations are at t or earlier.
    assert all("future" not in name for name in b["predictor_config"]["features"].split(","))
    project=config(ds,b["predictor_config"])
    trained=c.post("/studio/api/run",json=project)
    assert trained.status_code==200,trained.json
    r=trained.json["result"]
    split=trained.json["artifacts"]["split"]
    assert split["group_column"]=="trajectory_id" and set(split["train_groups"]).isdisjoint(split["test_groups"])
    assert r["group_overlap"]==0 and r["csi_nmse"]>0 and r["persistence_nmse"]>0
    assert math.isclose(r["csi_gain_dB"],10*math.log10(r["persistence_nmse"]/r["csi_nmse"]))
    replay=run_project({**project,"action":"ml-predict","predictor_model":trained.json["artifacts"]["model"],
                        "dataset":{**ds,"rows":[ds["rows"][j] for j in split["test_indices"]]}})
    assert [x["prediction"] for x in trained.json["rows"]]==[x["prediction"] for x in replay["rows"]]
    # CSV re-import preserves the trajectory ID and known column contract.
    csv_data={k:ds[k] for k in ("schema","columns","rows")}
    csv_case=run_project(config(csv_data,b["predictor_config"]))
    assert math.isclose(csv_case["result"]["csi_nmse"],r["csi_nmse"])


def test_reject_group_leak_and_resource_overflow():
    a=run_project({"action":"csi-dataset"})["artifacts"]
    p=config(a["dataset"],{**a["predictor_config"],"groupColumn":""})
    with pytest.raises(ValidationError,match="trajectory_id"):
        run_project(p)
    with pytest.raises(ValidationError,match="5000"):
        run_project({"action":"csi-dataset","csi":{"steps":192,"trajectories":80}})
    with pytest.raises(ValidationError):
        run_project({"action":"csi-dataset","csi":{"horizon":0}})

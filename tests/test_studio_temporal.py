"""Discrete clock, typed state and native simulation causality regressions."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

pytest.importorskip("flask")
from app.studio import run_project, _project
from app.studio_temporal import validate_delay_state
from app.validators import ValidationError
from web_auth_helpers import test_app as create_app, signed_client


def node(ident, kind, xyz=(0, 0, 0), **params):
    return {"id": ident, "name": ident, "type": kind, "params": params,
            "x": xyz[0], "y": xyz[1], "z": xyz[2]}


def wire(a, b, domain="control"):
    return {"id": f"{a}-{b}-{domain}", "source": a, "target": b,
            "sourceHandle": domain + "-out", "targetHandle": domain + "-in"}


def project(nodes, edges=(), *, steps=3, dt=0.5, velocities=None, seed=42, **extra):
    return {"action": "temporal-run", "nodes": list(nodes), "edges": list(edges),
            "settings": {"engine": "lightris", "seed": seed},
            "temporal_config": {"steps": steps, "dt_s": dt, "velocities_m_s": velocities or {}}, **extra}


def records(tick):
    return {n["id"]: n for n in tick["graph"]["nodes"]}


def command(tick, ident):
    return records(tick)[ident]["outputs"]["control-out"]["value"]


def timeline(p):
    return run_project(p)["temporal"]["ticks"]


def delay_loop():
    # Distinct initial commands swap every tick: this proves all captures
    # commit simultaneously, not immediately in ID/topological execution order.
    return project([node("A", "control-delay", initialAzimuthDeg=10),
                    node("B", "control-delay", initialAzimuthDeg=-40)],
                   [wire("A", "B"), wire("B", "A")])


def test_delays_swap_atomically_and_expose_capture_edges():
    p = delay_loop()
    passive = deepcopy(p)
    result = run_project(p)
    assert p == passive
    assert result["action"] == "temporal-run"
    assert result["temporal"]["schema"] == "waveflow-temporal-v1"
    assert result["result"]["executed_nodes"] == 6
    assert result["result"]["delay_nodes"] == 2
    ticks = result["temporal"]["ticks"]
    assert [(command(t, "A")["azimuth_deg"], command(t, "B")["azimuth_deg"]) for t in ticks] == [
        (10, -40), (-40, 10), (10, -40)]
    assert [t["time_s"] for t in ticks] == [0, 0.5, 1]
    assert [records(t)["A"]["summary"]["source_tick"] for t in ticks] == [None, 0, 1]
    assert [t["seed"] for t in ticks] == [42, 43, 44]
    for t in ticks:
        assert t["graph"]["order"] == ["A", "B"]
        assert t["result"]["edges"] == 2
        assert all(e["delay_ticks"] == 1 and e["artifact_kind"] == "beam-command"
                   for e in t["graph"]["edges"])
    assert result["temporal"]["final_delay_state"]["A"]["value"]["azimuth_deg"] == -40
    assert result["result"]["evidence_bytes"] == len(json.dumps(result["temporal"], sort_keys=True,
                                                               separators=(",", ":"), allow_nan=False).encode())
    # Stateless REST run: no previous final state is implicitly reused.
    assert run_project(p) == result
    p["nodes"].reverse()
    p["edges"].reverse()
    assert run_project(p) == result


def test_phase_controller_feedback_and_delay_is_temporal_only():
    p = project([node("D", "control-delay", initialAzimuthDeg=200), node("P", "phase-controller", mode="input")],
                [wire("D", "P"), wire("P", "D")])
    assert all(command(t, "P")["azimuth_deg"] == -160 for t in timeline(p))
    with pytest.raises(ValidationError, match="requires temporal-run"):
        run_project({**p, "action": "graph-run"})


def test_bare_algebraic_cycle_rejected_even_in_temporal_mode():
    p = project([node("A", "phase-controller", mode="input"), node("B", "phase-controller", mode="input"),
                 node("D", "control-delay"), node("S", "phase-controller")],
                [wire("A", "B"), wire("B", "A"), wire("S", "D")])
    with pytest.raises(ValidationError, match="same-tick cycle"):
        run_project(p)


def test_delay_requires_single_typed_input_and_rejects_wrong_artifact():
    p = project([node("D", "control-delay")])
    with pytest.raises(ValidationError, match="Required input"):
        run_project(p)
    p["nodes"].append(node("C", "codebook"))
    p["edges"].append(wire("C", "D"))
    with pytest.raises(ValidationError, match="Temporal tick 0.*only beam-command"):
        run_project(p)
    p["nodes"].append(node("S", "phase-controller"))
    p["edges"].append(wire("S", "D"))
    with pytest.raises(ValidationError, match="only one input"):
        run_project(p)


def test_validated_state_checks_destinations_and_type():
    nodes, *_ = _project(delay_loop())
    with pytest.raises(ValidationError, match="match all"):
        validate_delay_state({}, nodes)
    state = {n["id"]: {"kind": "beam-command", "value": {"azimuth_deg": 4, "source": n["id"], "ris_id": "unknown"}}
             for n in nodes}
    with pytest.raises(ValidationError, match="invalid ris_id"):
        validate_delay_state(state, nodes)
    state["A"]["value"].pop("ris_id")
    state["A"]["value"]["fixed_panel"] = "true"
    with pytest.raises(ValidationError, match="must be boolean"):
        validate_delay_state(state, nodes)


def test_fixed_panel_command_retains_executable_elevation_and_prior_tick():
    p = project([node("P", "phase-controller", mode="fixed-azimuth", azimuthDeg=20, elevationDeg=15),
                 node("D", "control-delay", initialAzimuthDeg=0)], [wire("P", "D")], steps=2)
    t0, t1 = timeline(p)
    assert "fixed_panel" not in command(t0, "D")
    assert command(t1, "D")["fixed_panel"] is True
    assert command(t1, "D")["azimuth_deg"] == 20
    assert command(t1, "D")["elevation_deg"] == 15


def test_moving_target_matches_independent_radar_range_velocity_and_doppler():
    p = project([node("A", "ap", (0, 2, 1)), node("U", "ue", (6, 8, 0)),
                 node("S", "radar", (0, 0, 0), freqGHz=77, target="U", range=40)],
                [wire("A", "U", "rf")], steps=4, dt=0.25, velocities={"U": [2, -1, 0]}, seed=2**32-2)
    old = np.random.get_state()
    before = deepcopy(p)
    first = run_project(p)
    second = run_project(p)
    after = np.random.get_state()
    assert p == before and first == second
    assert old[0] == after[0] and np.array_equal(old[1], after[1]) and old[2:] == after[2:]
    ticks = first["temporal"]["ticks"]
    assert [t["seed"] for t in ticks] == [2**32-2, 2**32-1, 0, 1]
    for i, t in enumerate(ticks):
        x, y = 6 + 0.5*i, 8 - 0.25*i
        true_range = math.hypot(x, y)
        radial = (2*x-y)/true_range
        assert t["positions_m"]["U"] == pytest.approx([x, y, 0])
        summary = records(t)["S"]["summary"]
        assert summary["radar_range_m"] == pytest.approx(true_range)
        assert summary["radar_radial_velocity_m_s"] == pytest.approx(radial)
        assert summary["radar_doppler_Hz"] == pytest.approx(-2*radial*77e9/299792458)
        # The RF result really evaluates the moved native scene, not a stale
        # graph summary from the initial snapshot.
        n = deepcopy(p["nodes"])
        n[1].update(x=x, y=y)
        n[1]["params"].update(velocityX=2, velocityY=-1, velocityZ=0)
        independent = run_project({**p, "nodes": n, "action": "graph-run",
                                   "settings": {**p["settings"], "seed": t["seed"]}})
        assert records(t)["U"]["summary"] == records(independent)["U"]["summary"]
        assert records(t)["S"]["summary"] == records(independent)["S"]["summary"]


def test_single_tick_dag_reuses_identical_native_artifacts():
    p = project([node("A", "rf-source", freqGHz=5.8, powerDbm=-30),
                 node("L", "amp", gainDb=15, noiseFigureDb=2), node("R", "rf-receiver")],
                [wire("A", "L", "rf"), wire("L", "R", "rf")], steps=1)
    tick, = timeline(p)
    static = run_project({**p, "action": "graph-run"})
    assert tick["graph"] == static["graph"]
    assert tick["result"]["evidence_bytes"] == static["result"]["evidence_bytes"]


def test_actual_rf_metric_frozen_inference_feedback_uses_previous_tick():
    # Synthetic monotone training fixture exercises the *real* model adapter,
    # without making a claim that SNR alone identifies an optimal azimuth.
    predictor_params = {"algorithm": "ridge", "task": "regression", "features": "snr_dB",
                        "targets": "azimuth_deg", "seed": 3}
    tr = run_project({"action": "ml-train", "nodes": [node("DATA", "data-input"), node("F", "features", method="none"),
                       node("P", "ml-predictor", **predictor_params)],
                      "edges": [wire("DATA", "F", "sensor"), wire("F", "P", "ml")],
                      "dataset": {"schema": "waveflow-ml-v1", "columns": ["snr_dB", "azimuth_deg"],
                                  "rows": [[float(i), 10 + i/5] for i in range(-100, 100)]}})
    model = tr["artifacts"]["model"]
    p = project([node("A", "ap", (0, 2, 1), freqGHz=5.8), node("R", "ris", (5, 2, 1), arraySize=4, bits=1),
                 node("U", "ue", (8, 6, 1)), node("M", "rf-metrics", columns="snr_dB"),
                 node("F", "features", method="none"), node("P", "ml-predictor", mode="predict", **predictor_params),
                 node("C", "controller", policy="predicted-azimuth", target="azimuth_deg", risId="R"),
                 node("D", "control-delay", initialAzimuthDeg=0)],
                 [wire("A", "R", "rf"), wire("R", "U", "rf"), wire("U", "M", "sensor"), wire("M", "F", "sensor"),
                  wire("F", "P", "ml"), wire("P", "C"), wire("C", "D"), wire("D", "R")],
                 predictor_model=model, velocities={"U": [0, 1, 0]})
    ticks = timeline(p)
    assert command(ticks[0], "D")["azimuth_deg"] == 0
    for i, t in enumerate(ticks):
        by_id = records(t)
        assert by_id["P"]["summary"]["split_strategy"] == "frozen-inference"
        assert by_id["P"]["summary"]["model_sha256"] == tr["result"]["model_sha256"]
        assert by_id["R"]["summary"]["commanded_azimuth_deg"] == command(t, "D")["azimuth_deg"]
        assert by_id["M"]["outputs"]["sensor-out"]["value"]["rows"][0][1] == by_id["U"]["summary"]["snr_dB"]
        if i:
            assert command(t, "D")["ris_id"] == "R"
            assert command(t, "D")["azimuth_deg"] == pytest.approx(command(ticks[i-1], "C")["azimuth_deg"])
    assert command(ticks[0], "C")["azimuth_deg"] != 0
    assert command(ticks[1], "D")["azimuth_deg"] != 0


@pytest.mark.parametrize("edit,match", [
    (lambda p: p.update(temporal_config=[]), "temporal_config"),
    (lambda p: p["temporal_config"].update(typo=1), "temporal_config"),
    (lambda p: p["temporal_config"].update(steps=0), "steps"),
    (lambda p: p["temporal_config"].update(steps=65), "steps"),
    (lambda p: p["temporal_config"].update(steps=1.5), "steps"),
    (lambda p: p["temporal_config"].update(steps=True), "steps"),
    (lambda p: p["temporal_config"].update(steps=10**1000), "steps"),
    (lambda p: p["temporal_config"].update(dt_s=0), "dt_s"),
    (lambda p: p["temporal_config"].update(dt_s=math.inf), "dt_s"),
    (lambda p: p["settings"].update(seed=-1), "seed"),
    (lambda p: p["temporal_config"].update(velocities_m_s=[]), "velocities_m_s"),
    (lambda p: p["temporal_config"].update(velocities_m_s={"B": [1, 2, 3]}), "mov.*node IDs|only existing"),
    (lambda p: p["nodes"][0]["params"].update(initialAzimuthDeg=361), "initialAzimuthDeg"),
])
def test_input_validation(edit, match):
    p = delay_loop()
    edit(p)
    with pytest.raises(ValidationError, match=match):
        run_project(p)


@pytest.mark.parametrize("velocity", [[1, 2], [1, 2, 3, 4], [1, True, 3], [1, "2", 3], [1, math.nan, 3], [0, 0, 101]])
def test_invalid_velocity(velocity):
    p = project([node("H", "human"), node("P", "phase-controller")], velocities={"H": velocity})
    with pytest.raises(ValidationError):
        run_project(p)


def test_trajectory_validated_before_execution():
    p = project([node("H", "human", (9999, 0, 0)), node("P", "phase-controller")],
                velocities={"H": [100, 0, 0]})
    with pytest.raises(ValidationError, match="trajectory exceeds"):
        run_project(p)


def test_work_and_evidence_limits(monkeypatch):
    p = project([node(f"P{i}", "phase-controller") for i in range(9)], steps=64)
    with pytest.raises(ValidationError, match="512 total node"):
        run_project(p)
    p = project([node("G", "dataset-generator")], steps=17)
    with pytest.raises(ValidationError, match="16 heavy block"):
        run_project(p)
    # A high fan-in topology can exceed the candidate-route budget even while
    # respecting the number of graph executions and per-graph node cap.
    aps = [node(f"AP{i}", "ap", (i, 0, 1)) for i in range(9)]
    ues = [node(f"U{i}", "ue", (i, 9, 1)) for i in range(9)]
    p = project(aps + ues, [wire(a["id"], u["id"], "rf") for a in aps for u in ues], steps=7)
    with pytest.raises(ValidationError, match="512 native candidate route"):
        run_project(p)
    import app.studio_temporal as temporal
    monkeypatch.setattr(temporal, "MAX_TEMPORAL_BYTES", 500)
    with pytest.raises(ValidationError, match="Temporal evidence exceeds"):
        run_project(delay_loop())


def test_component_seed_override_and_default_clock():
    p = project([node("H", "human", (6, 5, 0)), node("S", "radar", seed=9, rangeStd=0.1)])
    p.pop("temporal_config")
    p["settings"].pop("seed")
    ticks = timeline(p)
    assert len(ticks) == 5
    assert [t["time_s"] for t in ticks] == pytest.approx([0, .1, .2, .3, .4])
    assert [t["seed"] for t in ticks] == list(range(5))
    samples = [records(t)["S"]["summary"] for t in ticks]
    assert samples[0]["provenance"]["seed"] == 9
    assert all(s == samples[0] for s in samples)


def test_temporal_auth_api_cli_and_no_extra_config_or_state():
    p = delay_loop()
    client = signed_client(create_app())
    r = client.post("/studio/api/run", json=p)
    assert r.status_code == 200, r.get_json()
    result = r.get_json()
    cli = client.post("/studio/api/cli", json={**p, "command": "temporal-run"})
    assert cli.status_code == 200, cli.get_json()
    assert cli.get_json()["temporal"] == result["temporal"]
    assert cli.get_json()["result"] == result["result"]
    assert "temporal_sha256" in cli.get_json()["output"]
    # Front-end config cannot smuggle state from another run.
    response = client.post("/studio/api/run", json={**p, "temporal_config": {"steps": 2, "initial_state": {}}})
    assert response.status_code == 400

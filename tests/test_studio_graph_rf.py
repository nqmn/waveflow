"""Component-level native parity and explicit RF artifact constraints."""
from copy import deepcopy
import math

import numpy as np
import pytest

pytest.importorskip("flask")
from app.studio import run_project
from app.studio_graph_rf import HANDLERS
from app.validators import ValidationError


def _node(ident, kind, x=0, y=0, **params):
    return {"id": ident, "name": ident, "type": kind, "x": x, "y": y, "z": 0, "params": params}


def _edge(source, target, src="rf-out", dst="rf-in"):
    return {"source": source, "target": target, "sourceHandle": src, "targetHandle": dst}


def _ctx(nodes, edges, selection=None, **settings):
    snapshot = {"nodes": nodes, "edges": edges,
                "settings": {"engine": "lightris", "seed": 19, **settings},
                "selection": selection or {}}
    return {**snapshot, "data": snapshot, "run_project": run_project}


def _run(ctx, ident, **inputs):
    node = next(n for n in ctx["nodes"] if n["id"] == ident)
    return HANDLERS[node["type"]](node, inputs, ctx)


@pytest.fixture
def wireless():
    return _ctx([_node("ap", "ap", 0, 2, freqGHz=5.8),
                 _node("ris", "ris", 5, 2, arraySize=8, bits=2, normalAngle=150),
                 _node("ue", "ue", 2, 4),
                 _node("wall", "wall", 4, 0, endX=4, endY=10, attenuationDb=10)],
                [_edge("ap", "ris"), _edge("ris", "ue")],
                {"ap": "ap", "ris": "ris", "ue": "ue"})


def _wireless_run(ctx, control=None):
    ap = _run(ctx, "ap")[0]["rf-out"]
    incoming = {"rf-in": [ap]}
    if control:
        incoming["control-in"] = [control]
    ris = _run(ctx, "ris", **incoming)[0]["rf-out"]
    return _run(ctx, "ue", **{"rf-in": [ris]})[0]["sensor-out"]["value"]


def test_native_wireless_route_with_wall_matches_existing_action(wireless):
    runtime = _wireless_run(wireless)
    ref = run_project({**wireless["data"], "action": "connect"})
    selected = runtime["selected"]
    assert selected["route"] == ["ap", "ris", "ue"]
    assert selected["result"]["snr_dB"] == pytest.approx(ref["result"]["snr_dB"])
    assert selected["result"]["pwr_dBm"] == pytest.approx(ref["result"]["pwr_dBm"])
    assert selected["phases"]["bits"] == ref["phases"]["bits"]
    np.testing.assert_allclose(selected["phases"]["phase_grid"]["quantized_deg"],
                               ref["phases"]["phase_grid"]["quantized_deg"])


def test_direct_wireless_route_accounts_for_wall(wireless):
    wireless["edges"].append(_edge("ap", "ue"))
    src = _run(wireless, "ap")[0]["rf-out"]
    result = _run(wireless, "ue", **{"rf-in": [src]})[0]["sensor-out"]["value"]["selected"]
    native = run_project({**wireless["data"], "action": "direct"})
    assert result["result"]["snr_dB"] == pytest.approx(native["result"]["snr_dB"])
    assert result["result"]["pwr_dBm"] == pytest.approx(native["result"]["pwr_dBm"])


def test_multi_ris_candidates_are_independent_not_coherent(wireless):
    wireless["nodes"].append(_node("ris2", "ris", 6, 5, arraySize=8))
    wireless["edges"].extend([_edge("ap", "ris2"), _edge("ris2", "ue")])
    src = _run(wireless, "ap")[0]["rf-out"]
    ris1 = _run(wireless, "ris", **{"rf-in": [src]})[0]["rf-out"]
    ris2 = _run(wireless, "ris2", **{"rf-in": [src]})[0]["rf-out"]
    result = _run(wireless, "ue", **{"rf-in": [ris1, ris2]})[0]["sensor-out"]["value"]
    assert len(result["links"]) == 2
    assert result["selected"]["result"]["snr_dB"] == max(l["result"]["snr_dB"] for l in result["links"])
    assert "independent" in result["policy"]
    for link in result["links"]:
        native = run_project({**wireless["data"], "action": "connect",
                              "selection": {"ap": "ap", "ris": link["route"][1], "ue": "ue"}})
        assert link["result"]["snr_dB"] == pytest.approx(native["result"]["snr_dB"])


def test_wrong_wire_or_frequency_does_not_fall_back(wireless):
    wireless["nodes"][1]["params"]["freqGHz"] = 28
    with pytest.raises(ValidationError, match="frequency mismatch"):
        _wireless_run(wireless)
    wireless["nodes"][1]["params"]["freqGHz"] = 5.8
    wireless["edges"].pop()
    with pytest.raises(ValidationError, match="unique wired link"):
        _wireless_run(wireless)


def test_no_serial_multi_ris_or_ambiguous_control(wireless):
    src = _run(wireless, "ap")[0]["rf-out"]
    ris = _run(wireless, "ris", **{"rf-in": [src]})[0]["rf-out"]
    wireless["nodes"].append(_node("ris2", "ris", 6, 5))
    with pytest.raises(ValidationError, match="serial multi-RIS"):
        _run(wireless, "ris2", **{"rf-in": [ris]})
    cmd = {"kind": "beam-command", "value": {"azimuth_deg": 140}}
    with pytest.raises(ValidationError, match="exactly one control-in"):
        _run(wireless, "ris", **{"rf-in": [src], "control-in": [cmd, cmd]})


def test_codebook_phase_command_controls_native_link(wireless):
    wireless["nodes"].extend([_node("book", "codebook", startDeg=110, stopDeg=170, stepDeg=15),
                              _node("ctl", "phase-controller", mode="codebook", beamIndex=2)])
    book = _run(wireless, "book")[0]["control-out"]
    assert book["value"]["angles_deg"] == [110, 125, 140, 155, 170]
    command = _run(wireless, "ctl", **{"control-in": [book]})[0]["control-out"]
    assert command["value"]["azimuth_deg"] == 140
    result = _wireless_run(wireless, command)
    ref = run_project({**wireless["data"], "nodes": wireless["nodes"][:4], "action": "connect",
                       "settings": {**wireless["settings"], "beamAngle": 140}})
    assert result["selected"]["result"]["snr_dB"] == pytest.approx(ref["result"]["snr_dB"])


def test_fixed_panel_diagnostic_is_separate_quantized_model(wireless):
    from app.studio_graph_rf import _phase_controller
    ctl = _node("ctl", "phase-controller", mode="fixed-azimuth", azimuthDeg=150, elevationDeg=0)
    command = _phase_controller(ctl, {}, wireless)[0]["control-out"]
    run = _wireless_run(wireless, command)["selected"]
    fixed = run["fixed_panel_diagnostic"]
    assert fixed["result"]["steering_allowed"] is True
    assert fixed["result"]["truth_within_fov"] is True
    assert fixed["result"]["phase_error_bounded"] is True
    assert "not link SNR" in fixed["result"]["scope"]
    assert "snr_dB" not in fixed["result"]
    grid = np.asarray(fixed["phases"]["phase_grid"]["quantized_deg"])
    assert grid.shape == (8, 8)
    np.testing.assert_allclose(np.mod(grid, 90), 0)
    ctl["params"]["azimuthDeg"] = 0
    command = _phase_controller(ctl, {}, wireless)[0]["control-out"]
    with pytest.raises(ValidationError, match="outside"):
        _wireless_run(wireless, command)


@pytest.mark.parametrize("kind", ["classification", "regression"])
def test_phase_input_prediction_guards(wireless, kind):
    wireless["nodes"].append(_node("ctl", "phase-controller", mode="input", target="azimuth_deg",
                                   predictionRow=7))
    pred = {"kind": "prediction", "value": {"result": {"task": kind, "targets": ["azimuth_deg"]},
                                            "rows": [{"row_index": 7, "prediction": 225}]}}
    if kind == "classification":
        with pytest.raises(ValidationError, match="regression"):
            _run(wireless, "ctl", **{"control-in": [pred]})
    else:
        result = _run(wireless, "ctl", **{"control-in": [pred]})[0]["control-out"]
        assert result["value"]["azimuth_deg"] == -135


@pytest.mark.parametrize("algorithm", ["linear", "coarse-fine", "hierarchical", "de"])
def test_native_sweep_adapter_returns_absolute_targeted_command(wireless, algorithm):
    wireless["nodes"].append(_node("sweep", "beam-sweep", algorithm=algorithm, fov=60, step=30))
    out = _run(wireless, "sweep")[0]["control-out"]
    command = out["value"]
    assert out["kind"] == "beam-command"
    assert command["ris_id"] == "ris" and command["ue_id"] == "ue"
    assert -180 <= command["azimuth_deg"] < 180
    assert math.isfinite(command["native_result"]["best_snr_dB"])
    # Native re-evaluation is a valid route; sweep metadata stays separate
    # because its fixed-normal measurement model may differ.
    runtime = _wireless_run(wireless, out)
    assert math.isfinite(runtime["selected"]["result"]["snr_dB"])


def test_rf_cascade_all_stages_and_metric_dataset():
    pytest.importorskip("skrf")
    nodes = [_node("src", "rf-source", powerDbm=-30, freqGHz=5.8),
             _node("amp", "amp", gainDb=15, noiseFigureDb=2),
             _node("filter", "filter", gainDb=-2),
             _node("pad", "attenuator", lossDb=3),
             _node("rx", "rf-receiver"), _node("metrics", "rf-metrics", columns="gain_dB,pwr_dBm")]
    path = [n["id"] for n in nodes[:-1]]
    ctx = _ctx(nodes, [_edge(a, b) for a,b in zip(path, path[1:])])
    artifact = _run(ctx, "src")[0]["rf-out"]
    for stage in path[1:-1]:
        artifact = _run(ctx, stage, **{"rf-in": [artifact]})[0]["rf-out"]
    result = _run(ctx, "rx", **{"rf-in": [artifact]})[0]["sensor-out"]
    assert result["value"]["gain_dB"] == pytest.approx(10)
    assert result["value"]["pwr_dBm"] == pytest.approx(-20)
    ref = run_project({**ctx["data"], "nodes": nodes[:-1], "action": "cascade"})["result"]
    assert result["value"]["noise_figure_dB"] == pytest.approx(ref["noise_figure_dB"])
    nf = 10**(.2) + (10**(.2)-1)/10**(1.5) + (10**(.3)-1)/10**(1.3)
    assert result["value"]["noise_figure_dB"] == pytest.approx(10*math.log10(nf))
    dataset = _run(ctx, "metrics", **{"sensor-in": [result]})[0]["sensor-out"]
    assert dataset["kind"] == "dataset"
    assert dataset["value"]["columns"] == ["route", "gain_dB", "pwr_dBm"]
    assert dataset["value"]["rows"][0][1:] == pytest.approx([10, -20])


def test_rf_metric_capture_checks_requested_columns(wireless):
    wireless["nodes"].append(_node("metrics", "rf-metrics", columns="snr_dB,pwr_dBm"))
    result = {"kind": "rf-metrics", "value": _wireless_run(wireless)}
    ds = _run(wireless, "metrics", **{"sensor-in": [result]})[0]["sensor-out"]["value"]
    assert ds["columns"] == ["route", "snr_dB", "pwr_dBm"]
    assert ds["rows"][0][1] == pytest.approx(result["value"]["selected"]["result"]["snr_dB"])
    wireless["nodes"][-1]["params"]["columns"] = "nonexistent"
    with pytest.raises(ValidationError, match="finite numeric"):
        _run(wireless, "metrics", **{"sensor-in": [result]})


def test_waveform_path_adapters_delegate_native(wireless):
    wireless["nodes"].extend([_node("ofdm", "waveform-analysis"), _node("paths", "path-selection")])
    out = _run(wireless, "ofdm")[0]["sensor-out"]
    assert out["kind"] == "waveform-result"
    assert out["value"]["instruments"]["source"] == "OFDM TX source"
    ref = run_project({**wireless["data"], "nodes": wireless["nodes"][:4], "action": "waveform"})
    np.testing.assert_allclose([row["i"] for row in out["value"]["instruments"]["time"]],
                               [row["i"] for row in ref["instruments"]["time"]])
    paths = _run(wireless, "paths")[0]["sensor-out"]
    native = run_project({**wireless["data"], "nodes": wireless["nodes"][:4], "action": "paths"})
    assert paths["value"]["result"]["paths"] == native["result"]["paths"]
    assert "advisory" in paths["value"]["model_scope"]

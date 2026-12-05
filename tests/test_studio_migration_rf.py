"""Wireless and measured RF research-component dependency regression."""
import pytest
pytest.importorskip("flask")

from app.studio import run_project
from app.studio_templates import get_template
from app.validators import ValidationError


def _run(project):
    graph = run_project({**project, "action": "graph-run"})
    return {node["id"]: node for node in graph["graph"]["nodes"]}


def _research(records, result_id):
    output = records[result_id]["outputs"]["sensor-out"]
    assert output["kind"] == "research-result"
    return output["value"]


def test_beam_analysis_uses_exact_upstream_link_and_phase_grid():
    template = get_template("01-single-ris")
    p = template["project"]
    records = _run(p)
    native = records["UE1"]["outputs"]["sensor-out"]["value"]["links"][0]
    research = _research(records, template["result_node_id"])
    for key in ("snr_dB", "pwr_dBm", "beam_angle", "quant_loss_dB"):
        assert research["result"][key] == native["result"][key]
    assert research["phases"] == native["phases"]


def test_parallel_selection_consumes_only_receiver_wired_candidates():
    template = get_template("03-multi-ris-selection")
    p = template["project"]
    p["edges"] = [e for e in p["edges"] if (e["source"], e["target"]) != ("RIS3", "UE1")]
    records = _run(p)
    research = _research(records, template["result_node_id"])
    assert research["result"]["candidate_count"] == 2
    assert {r["ris"] for r in research["rows"]} == {"RIS1", "RIS2"}
    assert len(records["UE1"]["outputs"]["sensor-out"]["value"]["links"]) == 2


def test_coherent_combiner_requires_two_actual_routes():
    p = get_template("04-cooperative-multi-ris")["project"]
    p["edges"] = [e for e in p["edges"] if (e["source"], e["target"]) != ("RIS2", "UE1")]
    with pytest.raises(ValidationError, match="2–8 wired RIS paths"):
        _run(p)


def test_measurement_replay_parameter_is_consumed_without_fallback_to_settings():
    template = get_template("09-johari-2025")
    p = template["project"]
    source = next(n for n in p["nodes"] if n["type"] == "measurement-replay")
    source["params"].update(paperEvmOffPct=50, paperRssiOnDbm=-40)
    p["settings"].update(paperEvmOffPct=57.30, paperRssiOnDbm=-43.71)
    research = _research(_run(p), template["result_node_id"])
    result = research["result"]
    assert result["evm_off_pct"] == 50
    assert result["rssi_on_dbm"] == -40
    assert result["snr_off_db"] == pytest.approx(6.020599913279624)
    assert result["paper_inputs_modified"] is True


def test_measurement_analysis_requires_a_compatible_wired_replay():
    p = get_template("09-johari-2025")["project"]
    p["edges"] = []
    with pytest.raises(ValidationError, match="Required input"):
        _run(p)
    p = get_template("09-johari-2025")["project"]
    source = next(n for n in p["nodes"] if n["type"] == "measurement-replay")
    source["type"] = "quantization-analysis"
    source["params"] = {"liuSeed": 42}
    with pytest.raises(ValidationError, match="evm-rssi-observations"):
        _run(p)

"""Independent analytical checks of the bounded wired baseband engine."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from app.studio import run_project
from app.studio_iq import HANDLERS
from app.validators import ValidationError
from core.signal_processor import Modulator


def node(ident, kind, **params):
    return {"id": ident, "name": ident, "type": kind, "x": 0, "y": 0,
            "z": 0, "params": params}


def edge(source, target, src="iq-out", dst="iq-in"):
    return {"source": source, "target": target, "sourceHandle": src, "targetHandle": dst}


def project(nodes, edges=(), seed=42):
    return {"nodes": nodes, "edges": list(edges), "settings": {"seed": seed},
            "action": "graph-run"}


def run(nodes, edges=(), seed=42):
    result = run_project(project(nodes, edges, seed))
    json.dumps(result, allow_nan=False)
    return {record["id"]: record for record in result["graph"]["nodes"]}


def value(records, ident, port):
    return records[ident]["outputs"][port]["value"]


def complex_array(items):
    return np.array([complex(v["real"], v["imag"]) for v in items])


def receiver_edges(iq_source, reference="tx"):
    return [edge(iq_source, "rx"), edge(reference, "rx", "ref-out", "ref-in")]


@pytest.mark.parametrize("waveform,modulation", [("qpsk", "QPSK"), ("16qam", "16QAM")])
def test_native_payload_mapping_and_scaled_tx(waveform, modulation):
    records = run([node("tx", "iq-tx", waveform=waveform, powerDbm=-7,
                        pilotSymbols=8, payloadSymbols=21, sampleRateMHz=2.5, freqGHz=28)])
    frame = value(records, "tx", "iq-out")
    ref = value(records, "tx", "ref-out")
    samples = complex_array(frame["samples"])
    assert len(samples) == 29
    assert records["tx"]["outputs"]["iq-out"]["kind"] == "iq-frame"
    assert frame["schema"] == "waveflow-iq-v1"
    assert frame["sample_rate_hz"] == 2.5e6
    assert frame["carrier_hz"] == 28e9
    assert frame["receiver_id"] is None
    assert frame["frame_id"] == ref["frame_id"]
    assert frame["source_id"] == "tx"
    assert frame["position_m"] == [0, 0, 0]
    assert "payload_bits" not in frame
    assert np.mean(np.abs(samples)**2) == pytest.approx(10**(-7/10))
    np.testing.assert_allclose(samples[:8], complex_array(ref["pilot_symbols"]))
    expected = Modulator(modulation).modulate(np.array(ref["payload_bits"]))
    np.testing.assert_allclose(samples[8:], expected * ref["tx_scale"])


@pytest.mark.parametrize("waveform", ["qpsk", "16qam"])
def test_scalar_ls_equalizer_known_gain(waveform):
    records = run([node("tx", "iq-tx", waveform=waveform, payloadSymbols=41),
                   node("gain", "iq-gain", gainDb=6),
                   node("fir", "iq-filter", taps="[[0.25,-0.75]]"),
                   node("rx", "iq-rx")],
                  [edge("tx", "gain"), edge("gain", "fir"), *receiver_edges("fir")])
    m = value(records, "rx", "sensor-out")
    ref = value(records, "tx", "ref-out")
    # Independent complex scalar oracle; the receiver only has measured pilots.
    h = 10**(6/20) * (0.25-0.75j)
    np.testing.assert_allclose(complex_array(m["estimated_csi"]), [h], atol=1e-13)
    expected = Modulator(waveform.upper()).modulate(np.array(ref["payload_bits"]))
    np.testing.assert_allclose(complex_array(m["equalized_symbols"]), expected, atol=1e-13)
    assert m["ber"] == 0
    assert m["evm_rms"] < 1e-13
    assert m["received_power_dbm"] == pytest.approx(20 + 20*math.log10(abs(h)))
    dataset = value(records, "rx", "data-out")
    assert dataset["schema"] == "waveflow-ml-v1"
    assert dataset["columns"] == ["subcarrier_index", "csi_re", "csi_im", "csi_mag", "csi_phase_rad"]
    np.testing.assert_allclose(dataset["rows"][0], [0, h.real, h.imag, abs(h), np.angle(h)])
    assert dataset["provenance"]["labelled"] is False


def test_ofdm_independent_cp_and_multipath_frequency_response_oracle():
    n, cp, count = 32, 5, 3
    # Several nontrivial delays, CP greater than or equal to max tap delay.
    taps = np.array([0.5+0.3j, 0, 0.25-0.05j, -0.05j])
    tap_json = json.dumps([[float(v.real), float(v.imag)] for v in taps])
    records = run([node("tx", "iq-tx", waveform="ofdm-qpsk", subcarriers=n, cpSamples=cp,
                        ofdmSymbols=count, powerDbm=3),
                   node("fir", "iq-filter", taps=tap_json), node("rx", "iq-rx")],
                  [edge("tx", "fir"), *receiver_edges("fir")])
    tx = complex_array(value(records, "tx", "iq-out")["samples"])
    filtered = complex_array(value(records, "fir", "iq-out")["samples"])
    ref = value(records, "tx", "ref-out")
    frame_td = tx.reshape(count+1, n+cp)
    np.testing.assert_array_equal(frame_td[:, :cp], frame_td[:, -cp:])
    np.testing.assert_allclose(filtered, np.convolve(tx, taps)[:len(tx)], atol=1e-13)
    assert np.mean(np.abs(tx)**2) == pytest.approx(10**(3/10))
    m = value(records, "rx", "sensor-out")
    expected_h = np.fft.fft(taps, n)
    np.testing.assert_allclose(complex_array(m["estimated_csi"]), expected_h, atol=1e-13)
    expected_syms = Modulator("QPSK").modulate(np.array(ref["payload_bits"]))
    np.testing.assert_allclose(complex_array(m["equalized_symbols"]), expected_syms, atol=1e-13)
    assert m["ber"] == 0
    assert m["evm_rms"] < 1e-13
    assert m["bits_compared"] == n*count*2


def test_zero_cp_is_valid_and_exact_non_round_sample_rate():
    records = run([node("tx", "iq-tx", waveform="ofdm-qpsk", subcarriers=17,
                        cpSamples=0, ofdmSymbols=2, sampleRateMHz=2.12345),
                   node("rx", "iq-rx")], receiver_edges("tx"))
    assert len(value(records, "tx", "iq-out")["samples"]) == 3*17
    assert value(records, "rx", "sensor-out")["evm_rms"] < 1e-13


def test_noise_absolute_power_and_per_dimension_variance():
    p = -16
    records = run([node("tx", "iq-tx", payloadSymbols=8176, powerDbm=-30),
                   node("noise", "iq-noise", noiseDbm=p)],
                  [edge("tx", "noise")])
    tx = complex_array(value(records, "tx", "iq-out")["samples"])
    rx = complex_array(value(records, "noise", "iq-out")["samples"])
    w = rx - tx
    variance = 10**(p/10)
    assert np.mean(abs(w)**2) == pytest.approx(variance, rel=.05)
    assert np.mean(w.real**2) == pytest.approx(variance/2, rel=.05)
    assert np.mean(w.imag**2) == pytest.approx(variance/2, rel=.05)
    assert abs(np.mean(w)) < .04*math.sqrt(variance)
    assert np.corrcoef(w.real, w.imag)[0, 1] == pytest.approx(0, abs=.04)
    altered = run([node("tx", "iq-tx", payloadSymbols=8176, powerDbm=20),
                   node("noise", "iq-noise", noiseDbm=p)], [edge("tx", "noise")])
    np.testing.assert_allclose(
        complex_array(value(altered, "noise", "iq-out")["samples"]) -
        complex_array(value(altered, "tx", "iq-out")["samples"]), w, atol=1e-13)


@pytest.mark.parametrize("waveform", ["qpsk", "ofdm-qpsk"])
def test_pilot_only_estimation_ignores_payload_truth(waveform):
    # Graph references are generated internally; direct handler testing applies
    # a deliberate counterfactual to demonstrate the estimator does not read truth.
    ctx = {"settings": {"seed": 20}}
    tx, _ = HANDLERS["iq-tx"](node("tx", "iq-tx", waveform=waveform), {}, ctx)
    rx = node("rx", "iq-rx")
    i = {"iq-in": [tx["iq-out"]], "ref-in": [tx["ref-out"]]}
    good, _ = HANDLERS["iq-rx"](rx, i, ctx)
    altered = deepcopy(i)
    altered["ref-in"][0]["value"]["payload_bits"] ^= 1
    # Forged channel truth must not influence estimation either.
    altered["iq-in"][0]["value"]["channel_truth"] = 17+3j
    bad, _ = HANDLERS["iq-rx"](rx, altered, ctx)
    good, bad = good["sensor-out"]["value"], bad["sensor-out"]["value"]
    np.testing.assert_array_equal(good["estimated_csi"], bad["estimated_csi"])
    np.testing.assert_array_equal(good["equalized_symbols"], bad["equalized_symbols"])
    assert good["ber"] == 0 and bad["ber"] == 1
    assert bad["evm_rms"] > 1


def test_receiver_metrics_use_measured_payload_even_under_noise():
    records = run([node("tx", "iq-tx", payloadSymbols=512, powerDbm=-20),
                   node("noise", "iq-noise", noiseDbm=-15), node("rx", "iq-rx")],
                  [edge("tx", "noise"), *receiver_edges("noise")])
    ref = value(records, "tx", "ref-out")
    samples = complex_array(value(records, "noise", "iq-out")["samples"])
    pilots = complex_array(ref["pilot_symbols"])
    h = sum(samples[:len(pilots)]*pilots.conj()) / sum(abs(pilots)**2)
    received = samples[len(pilots):]
    eq = received/h/ref["tx_scale"]
    truth = np.array(ref["payload_bits"])
    modem = Modulator("QPSK")
    # For QPSK, each bit is simply the sign of the corresponding dimension.
    observed_bits = np.column_stack([eq.real < 0, eq.imag < 0]).ravel()
    evm = np.sqrt(np.mean(abs(eq-modem.modulate(truth))**2))
    m = value(records, "rx", "sensor-out")
    assert m["ber"] == pytest.approx(np.mean(truth != observed_bits))
    assert m["ber"] > 0
    assert m["evm_rms"] == pytest.approx(evm)
    assert m["evm_snr_db"] == pytest.approx(-20*np.log10(evm))
    assert m["papr_db"] == pytest.approx(10*np.log10(max(abs(samples)**2)/np.mean(abs(samples)**2)))


def test_wrong_reference_frame_rejected_and_wrong_type_wire_rejected():
    nodes = [node("tx", "iq-tx"), node("other", "iq-tx"), node("rx", "iq-rx")]
    with pytest.raises(ValidationError, match="frame/reference mismatch"):
        run(nodes, receiver_edges("tx", "other"))
    with pytest.raises(ValidationError):
        run(nodes[:1]+nodes[2:], [edge("tx", "rx"), edge("tx", "rx", "iq-out", "ref-in")])


def test_wrong_receiver_target_rejected():
    ctx = {"settings": {}}
    tx, _ = HANDLERS["iq-tx"](node("tx", "iq-tx"), {}, ctx)
    tx["iq-out"]["value"]["receiver_id"] = "another-rx"
    with pytest.raises(ValidationError, match="receiver_id"):
        HANDLERS["iq-rx"](node("rx", "iq-rx"), {"iq-in": [tx["iq-out"]],
                                               "ref-in": [tx["ref-out"]]}, ctx)


def test_deterministic_node_seed_no_global_rng_change():
    nodes = [node("tx", "iq-tx"), node("noise", "iq-noise", noiseDbm=0)]
    wires = [edge("tx", "noise")]
    before = np.random.get_state()
    first = run(nodes, wires, seed=0)
    after = np.random.get_state()
    assert before[0] == after[0] and before[2:] == after[2:]
    np.testing.assert_array_equal(before[1], after[1])
    reversed_list = list(reversed(nodes))
    assert first == run(reversed_list, wires, seed=0)
    a = run([*reversed_list, node("isolated", "iq-tx")], wires, seed=0)
    assert first["noise"] == a["noise"]
    assert first["noise"] != run(nodes, wires, seed=1)["noise"]
    b = run([node("tx", "iq-tx"), node("noise2", "iq-noise", noiseDbm=0)],
            [edge("tx", "noise2")], seed=0)
    assert value(first, "noise", "iq-out")["samples"] != value(b, "noise2", "iq-out")["samples"]


def test_csi_dataset_is_consumable_by_existing_features_adapter():
    records = run([node("tx", "iq-tx", waveform="ofdm-qpsk"), node("rx", "iq-rx"),
                   node("features", "features")],
                  [*receiver_edges("tx"), edge("rx", "features", "data-out", "sensor-in")])
    got = value(records, "features", "ml-out")["dataset"]
    assert got == value(records, "rx", "data-out")


@pytest.mark.parametrize("params", [
    {"waveform": "unsupported"}, {"sampleRateMHz": -1}, {"powerDbm": 100},
    {"pilotSymbols": 8192, "payloadSymbols": 1}, {"payloadSymbols": 1.5},
    {"waveform": "ofdm-qpsk", "subcarriers": 1024, "cpSamples": 1024, "ofdmSymbols": 4},
    {"waveform": "ofdm-qpsk", "subcarriers": 16, "cpSamples": 17},
])
def test_invalid_tx_limits(params):
    with pytest.raises(ValidationError):
        run([node("tx", "iq-tx", **params)])


@pytest.mark.parametrize("kind,params", [
    ("iq-gain", {"gainDb": -101}), ("iq-noise", {"noiseDbm": "-inf"}),
    ("iq-filter", {"taps": "[[NaN,0]]"}), ("iq-filter", {"taps": "[[0,true]]"}),
    ("iq-filter", {"taps": "[1,2]"}), ("iq-filter", {"taps": "[]"}),
    ("iq-filter", {"taps": json.dumps([[1,0]]*65)}),
])
def test_invalid_stage_limits(kind, params):
    with pytest.raises(ValidationError):
        run([node("tx", "iq-tx"), node("stage", kind, **params)], [edge("tx", "stage")])


def test_zero_channel_rejected_instead_of_fabricating_csi():
    with pytest.raises(ValidationError, match="zero/too small"):
        run([node("tx", "iq-tx"), node("fir", "iq-filter", taps="[[0,0]]"),
             node("rx", "iq-rx")], [edge("tx", "fir"), *receiver_edges("fir")])


def test_excessive_stage_power_is_bounded():
    nodes = [node("tx", "iq-tx", powerDbm=40),
             *[node(f"gain{i}", "iq-gain", gainDb=100) for i in range(3)]]
    edges = [edge("tx", "gain0"), edge("gain0", "gain1"), edge("gain1", "gain2")]
    with pytest.raises(ValidationError, match="bounded samples"):
        run(nodes, edges)

@pytest.mark.parametrize("kind,params", [
    ("iq-tx", {"freqGHz": 10**1000}), ("iq-tx", {"payloadSymbols": 10**1000}),
    ("iq-gain", {"gainDb": 10**1000}), ("iq-noise", {"noiseDbm": 10**1000}),
])
def test_huge_numeric_parameters_fail_as_validation(kind, params):
    with pytest.raises(ValidationError):
        if kind == "iq-tx":
            run([node("tx", kind, **params)])
        else:
            run([node("tx", "iq-tx"), node("stage", kind, **params)], [edge("tx", "stage")])

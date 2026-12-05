"""Independent numerical checks of deterministic scalar IQ geometry."""
import math

import numpy as np
import pytest

from app.studio_iq_propagation import HANDLERS
from app.validators import ValidationError

C = 300_000_000.0
FREQ = 5.8e9
LAMBDA = C / FREQ
K = 2 * math.pi / LAMBDA
SOURCE = np.array([0., 0.25, 1.8])
TARGET = np.array([2., 1.8, 2.2])
PANEL = np.array([5., 0.4, 2.0])
SIGNAL = np.array([1+1j, -1+1j, 1-1j, -1-1j, 2+1j, .1-.9j])


def _node(kind, ident, position, **params):
    x, y, z = position
    return dict(id=ident, name=ident + "-name", type=kind, x=x, y=y, z=z, params=params)


def _frame(**kwargs):
    return {"kind": "iq-frame", "value": {
        "schema": "waveflow-iq-v1", "frame_id": "frame", "source_id": "tx",
        "waveform": "qpsk", "samples": SIGNAL.copy(), "sample_rate_hz": 1e6,
        "carrier_hz": FREQ, "receiver_id": None, "position_m": SOURCE.tolist(), **kwargs,
    }}


def _rx(target=TARGET):
    return _node("iq-rx", "rx", target)


def _run(kind, node, frame, nodes, command=None):
    entries = {"iq-in": [frame]}
    if command is not None:
        entries["control-in"] = [command]
    outputs, summary = HANDLERS[kind](node, entries, {"nodes": nodes})
    return outputs["iq-out"], summary


def _direct(frame=None, target=TARGET, walls=(), **p):
    rx = _rx(target)
    node = _node("iq-channel", "channel", [99., 99., 99.], receiverId=rx["id"], **p)
    return _run("iq-channel", node, frame if frame else _frame(), [node, rx, *walls])


def _ris(frame=None, panel=PANEL, target=TARGET, walls=(), command=None, **p):
    rx = _rx(target)
    node = _node("iq-ris", "panel", panel, receiverId=rx["id"], **p)
    return _run("iq-ris", node, frame if frame else _frame(), [node, rx, *walls], command)


def _coefficient(summary):
    return complex(summary["channel_re"], summary["channel_im"])


def _scalar_friis(distance):
    # Reference in SI, independent of the native Physics implementation.
    return LAMBDA / (4 * math.pi * distance) * np.exp(-1j * K * distance)


def _reference_elements(side, spacing=.5, angle=180):
    # Direct Cartesian reference grid rather than invoking the grid helper.
    a = math.radians(angle)
    horizontal = np.array([-math.sin(a), math.cos(a), 0])
    answer = []
    for row in range(side):
        for col in range(side):
            answer.append(PANEL + spacing * LAMBDA * (
                (row - (side-1)/2) * horizontal + np.array([0, 0, col-(side-1)/2])))
    return answer


def _ris_reference(states, side, bits=1, spacing=.5, angle=180, target=TARGET):
    return np.array([
        _scalar_friis(np.linalg.norm(e - SOURCE)) * _scalar_friis(np.linalg.norm(e - target))
        * np.exp(2j * math.pi * state / 2**bits)
        for e, state in zip(_reference_elements(side, spacing, angle), states)
    ])


def test_direct_friis_complex_amplitude_and_power():
    frame = _frame()
    result, summary = _direct(frame)
    distance = np.linalg.norm(TARGET - SOURCE)
    expected = _scalar_friis(distance)
    assert result["kind"] == "iq-frame"
    assert result["value"]["receiver_id"] == "rx"
    assert result["value"]["position_m"] == TARGET.tolist()
    assert result["value"]["frame_id"] == frame["value"]["frame_id"]
    assert frame["value"]["receiver_id"] is None
    assert np.array_equal(frame["value"]["samples"], SIGNAL)
    assert np.allclose(result["value"]["samples"], SIGNAL * expected, rtol=1e-12, atol=1e-14)
    assert _coefficient(summary) == pytest.approx(expected, rel=1e-12, abs=1e-14)
    assert summary["channel_gain_db"] == pytest.approx(20*math.log10(abs(expected)))
    assert summary["delay_s"] == pytest.approx(distance/C)
    assert summary["delay_samples"] == 0
    assert summary["power_mw"] == pytest.approx(np.mean(abs(SIGNAL * expected)**2))


def test_direct_resolves_receiver_name_and_ignores_channel_node_xyz():
    rx = _rx()
    node = _node("iq-channel", "channel", [9., 4., 23.], receiverId=rx["name"])
    result, summary = _run("iq-channel", node, _frame(), [rx, node])
    assert result["value"]["receiver_id"] == rx["id"]
    assert summary["distance_m"] == pytest.approx(np.linalg.norm(TARGET - SOURCE))


def test_native_wall_traversal_is_amplitude_loss_not_power_factor():
    wall = _node("wall", "wall", [1., -4., 99.], endX=1., endY=4., attenuationDb=20.)
    bare, sb = _direct()
    blocked, sw = _direct(walls=[wall])
    # Native wall model is a 2D XY line intersection, including this high wall.
    assert sw["wall_loss_db"] == pytest.approx(20)
    assert blocked["value"]["samples"] == pytest.approx(bare["value"]["samples"] * .1)
    assert sw["output_power_dbm"] == pytest.approx(sb["output_power_dbm"]-20)


@pytest.mark.parametrize(("distance", "expected_delay"), [(7.8, 3), (7.2, 2), (30., 10), (.6, 0)])
def test_integer_delay_is_causal_padded_truncated(distance, expected_delay):
    target = SOURCE + [distance, 0, 0]
    result, s = _direct(_frame(sample_rate_hz=100e6), target=target, delayMode="integer")
    expected = np.zeros_like(SIGNAL)
    if expected_delay < len(SIGNAL):
        expected[expected_delay:] = SIGNAL[:len(SIGNAL)-expected_delay] * _scalar_friis(distance)
    assert result["value"]["samples"] == pytest.approx(expected, abs=1e-14)
    assert s["delay_samples"] == expected_delay
    assert s["delay_s"] == pytest.approx(distance / C)
    assert s["applied_delay_s"] == pytest.approx(expected_delay/100e6)
    assert abs(s["delay_error_s"]) <= .5/100e6
    if expected_delay >= len(SIGNAL):
        assert s["output_power_dbm"] is None


def test_ris_binary_focus_matches_independent_spherical_element_sum():
    side = 4
    positions = _reference_elements(side)
    distances = [np.linalg.norm(e - SOURCE) + np.linalg.norm(e - TARGET) for e in positions]
    # Nearest binary states using the phase reference of the first element.
    states = [int(math.floor(K*(d-distances[0])/math.pi + .5)) % 2 for d in distances]
    assert set(states) == {0, 1}
    h = _ris_reference(states, side)
    result, s = _ris(arraySize=side)
    assert s["oracle_focus"] is True
    assert s["phase_states"] == states
    assert s["phase_radians"] == pytest.approx(np.array(states) * math.pi)
    assert s["element_channels"] == pytest.approx(h, abs=1e-15)
    assert _coefficient(s) == pytest.approx(sum(h), rel=1e-11, abs=1e-15)
    assert result["value"]["samples"] == pytest.approx(SIGNAL * sum(h), abs=1e-14)
    assert s["path_delay_min_s"] == pytest.approx(min(distances) / C)
    assert s["path_delay_max_s"] == pytest.approx(max(distances) / C)
    assert "not full-wave" in s["model"]


@pytest.mark.parametrize("states", ["[0,1,2,3]", [0, 1, 2, 3]])
def test_ris_quantized_explicit_states_and_efficiency(states):
    output, s = _ris(arraySize=2, bits=2, mode="states", phaseStates=states, efficiency=.4,
                     spacingLambda=.7, normalAngle=170)
    expected = .4 * sum(_ris_reference([0, 1, 2, 3], 2, bits=2, spacing=.7, angle=170))
    assert not s["oracle_focus"]
    assert _coefficient(s) == pytest.approx(expected, abs=1e-14)
    assert output["value"]["samples"] == pytest.approx(expected * SIGNAL, abs=1e-14)


def test_ris_uniform_state_global_phase_and_zero_efficiency():
    _, zero = _ris(arraySize=2, mode="uniform", uniformState=0)
    _, one = _ris(arraySize=2, mode="uniform", uniformState=1)
    muted, off = _ris(arraySize=2, mode="uniform", efficiency=0)
    assert _coefficient(zero) == pytest.approx(-_coefficient(one), abs=1e-15)
    assert np.array_equal(muted["value"]["samples"], np.zeros_like(SIGNAL))
    assert off["channel_gain_db"] is None
    assert off["output_power_dbm"] is None


def _command(azimuth=164., elevation=7., **extra):
    return {"kind": "beam-command", "value": dict(angle_reference="absolute azimuth",
                                                   azimuth_deg=azimuth, elevation_deg=elevation,
                                                   **extra)}


def test_ris_explicit_beam_uses_direction_not_actual_receiver_truth():
    side = 3
    bits = 3
    command = _command(ris_id="panel", ue_id="rx")
    _, s = _ris(arraySize=side, bits=bits, mode="beam", command=command)
    _, moved = _ris(arraySize=side, bits=bits, mode="beam", command=command, target=[1., -.5, 1.3])
    phi, theta = math.radians(164), math.radians(7)
    direction = np.array([math.cos(theta)*math.cos(phi), math.cos(theta)*math.sin(phi), math.sin(theta)])
    paths = [np.linalg.norm(e-SOURCE) - np.dot(e-PANEL, direction)
             for e in _reference_elements(side)]
    levels = 2**bits
    states = [int(math.floor(levels*(p-paths[0])/LAMBDA+.5)) % levels for p in paths]
    assert s["phase_states"] == moved["phase_states"] == states
    assert s["oracle_focus"] is False
    assert _coefficient(s) == pytest.approx(sum(_ris_reference(states, side, bits)), abs=1e-14)
    assert _coefficient(moved) != pytest.approx(_coefficient(s), abs=1e-10)


def test_ris_center_wall_losses_and_envelope_delay():
    # x=3 intersects both center rays, adding wall loss on both hops.
    wall = _node("wall", "wall", [3., -4., 0.], endX=3., endY=4., attenuationDb=6.)
    frame = _frame(sample_rate_hz=100e6)
    bare, s0 = _ris(frame, arraySize=2)
    blocked, s = _ris(frame, arraySize=2, walls=[wall], delayMode="integer")
    delay = (np.linalg.norm(PANEL-SOURCE) + np.linalg.norm(PANEL-TARGET)) / C
    n = int(math.floor(delay * 100e6 + .5))
    expected = np.zeros_like(SIGNAL)
    expected[n:] = bare["value"]["samples"][:len(SIGNAL)-n] * 10**(-12/20)
    assert s["delay_samples"] == n
    assert s["delay_s"] == pytest.approx(delay)
    assert s["wall_loss_incident_db"] == s["wall_loss_outgoing_db"] == 6
    assert s["wall_loss_db"] == 12
    assert _coefficient(s) == pytest.approx(_coefficient(s0)*10**(-12/20), rel=1e-12)
    assert blocked["value"]["samples"] == pytest.approx(expected, abs=1e-14)


def _combine(*branches):
    node = _node("iq-combine", "combine", [0., 0., 0.])
    outputs, summary = HANDLERS["iq-combine"](node, {"iq-in": list(branches)}, {})
    return outputs["iq-out"]["value"], summary


def test_coherent_branch_sum_and_exact_cancellation():
    direct, _ = _direct()
    ris, _ = _ris(arraySize=2)
    combined, s = _combine(direct, ris)
    assert combined["samples"] == pytest.approx(direct["value"]["samples"] + ris["value"]["samples"])
    doubled, s = _combine(direct, direct)
    assert doubled["samples"] == pytest.approx(2 * direct["value"]["samples"])
    assert s["output_power_mw"] == pytest.approx(2 * s["input_power_sum_mw"])
    neg = {"kind": "iq-frame", "value": {**direct["value"], "samples": -direct["value"]["samples"]}}
    cancelled, summary = _combine(direct, neg)
    assert np.array_equal(cancelled["samples"], np.zeros_like(SIGNAL))
    assert summary["output_power_mw"] == 0
    assert summary["output_power_dbm"] is None


@pytest.mark.parametrize("changes", [
    {"frame_id": "other"}, {"source_id": "other"}, {"carrier_hz": FREQ+1},
    {"sample_rate_hz": 2e6}, {"receiver_id": "other"}, {"position_m": [0., 0., 0.]},
    {"samples": SIGNAL[:-1]}, {"waveform": "16qam"},
])
def test_combine_mismatched_metadata_rejected(changes):
    direct, _ = _direct()
    bad = {"kind": "iq-frame", "value": {**direct["value"], **changes}}
    with pytest.raises(ValidationError, match="Coherent IQ branches"):
        _combine(direct, bad)


@pytest.mark.parametrize("count", [0, 1, 9])
def test_combine_branch_count_bounds(count):
    direct, _ = _direct()
    with pytest.raises(ValidationError, match="2–8"):
        _combine(*[direct]*count)


@pytest.mark.parametrize("changes", [
    {"arraySize": 17}, {"arraySize": 2.5}, {"bits": 0}, {"bits": 5},
    {"spacingLambda": 0.01}, {"spacingLambda": 1.5}, {"efficiency": -0.1},
    {"efficiency": 1.1}, {"normalAngle": 420}, {"mode": "guess"},
    {"mode": "states", "phaseStates": [0, 1]}, {"mode": "states", "phaseStates": "[0,0,1,true]"},
    {"mode": "states", "phaseStates": "[1,1,1,2]"}, {"mode": "states", "phaseStates": "not json"},
    {"mode": "uniform", "uniformState": 2},
])
def test_ris_parameters_fail_closed(changes):
    with pytest.raises(ValidationError):
        _ris(**{"arraySize": 2, **changes})


@pytest.mark.parametrize("command", [
    None, _command(azimuth=0.), _command(elevation=100.), _command(ris_id="different"),
    _command(ue_id="different"), {"kind": "prediction", "value": {}},
    {"kind": "beam-command", "value": {"azimuth_deg": 160, "angle_reference": "relative"}},
])
def test_ris_invalid_beam_input_rejected(command):
    with pytest.raises(ValidationError):
        _ris(arraySize=2, mode="beam", command=command)


def test_ris_nonbeam_mode_cannot_ignore_wire():
    with pytest.raises(ValidationError, match="consume"):
        _ris(arraySize=2, mode="focus", command=_command())


def test_invalid_geometry_and_serial_paths_rejected():
    with pytest.raises(ValidationError, match="half a wavelength"):
        _direct(target=SOURCE)
    with pytest.raises(ValidationError, match="front"):
        _ris(arraySize=2, target=PANEL+[1, 0, 0])
    with pytest.raises(ValidationError, match="front"):
        _ris(arraySize=2, normalAngle=0)
    with pytest.raises(ValidationError, match="half a wavelength"):
        # Just ahead of the array plane and centered on one element.
        target = _reference_elements(2)[0] + [-LAMBDA/100, 0, 0]
        _ris(arraySize=2, target=target)
    direct, _ = _direct()
    with pytest.raises(ValidationError, match="already delivered"):
        _ris(direct, arraySize=2)
    with pytest.raises(ValidationError, match="already delivered"):
        _direct(direct)
    with pytest.raises(ValidationError, match="same receiver"):
        _combine(_frame(), _frame())


@pytest.mark.parametrize("receiver", [None, "missing", "tx"])
def test_receiver_id_must_resolve_explicit_receiver(receiver):
    node = _node("iq-channel", "channel", [0., 0., 0.], receiverId=receiver)
    with pytest.raises(ValidationError, match="receiverId"):
        _run("iq-channel", node, _frame(), [node, _rx(), _node("iq-tx", "tx", SOURCE)])


def test_ambiguous_receiver_identifier_and_unknown_delay_model_rejected():
    node = _node("iq-channel", "channel", [0., 0., 0.], receiverId="rx")
    other = _node("iq-rx", "other", TARGET)
    other["name"] = "rx"
    with pytest.raises(ValidationError, match="exactly one"):
        _run("iq-channel", node, _frame(), [node, _rx(), other])
    with pytest.raises(ValidationError, match="delayMode"):
        _direct(delayMode="circular")


@pytest.mark.parametrize("changes", [
    {"schema": "other"}, {"samples": np.ones(6)}, {"samples": np.full(6, complex(np.nan))},
    {"samples": np.array([1+1e15j])}, {"waveform": ["qpsk"]},
    {"position_m": [0., 0., float("inf")]}, {"position_m": [0., 0., 1e5]},
    {"position_m": ["invalid", 0., 0.]}, {"carrier_hz": float("nan")},
    {"carrier_hz": 10**400}, {"sample_rate_hz": True}, {"sample_rate_hz": 0},
])
def test_invalid_frame_metadata_is_bounded(changes):
    with pytest.raises(ValidationError):
        _direct(_frame(**changes))


def test_ris_parameter_huge_integer_rejected_without_overflow():
    with pytest.raises(ValidationError):
        _ris(arraySize=10**400)


def test_coherent_sum_does_not_bypass_sample_amplitude_limit():
    frame = _frame(receiver_id="rx", position_m=TARGET.tolist(), samples=np.full(6, 1e12+0j))
    with pytest.raises(ValidationError, match="bounded samples"):
        _combine(frame, frame)

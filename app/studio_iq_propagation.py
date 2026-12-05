"""Bounded scalar complex-baseband geometry adapters for Studio.

These are deterministic narrowband free-space models, not native LightRIS or
SimRIS link evaluations. They share WaveFlow's Friis loss, array grid, phase
quantization, and XY wall attenuation primitives. Carrier phase always uses
exact geometric length; envelope time of flight is either omitted explicitly
(aligned) or rounded at the sample rate (integer).
"""
import json
import math

import numpy as np

from app.studio_iq import SCHEMA, WAVEFORMS, _dbm, _frame_output, _number, _power, _samples
from app.validators import ValidationError
from core.environment import Environment
from core.physics import C, Physics
from risnet.arrays.geometry import square_planar_grid
from risnet.arrays.quantization import quantize_uniform_phases, state_to_phase

_MAX_BRANCHES = 8


def _position(node):
    return np.array([node[k] for k in ("x", "y", "z")], dtype=float)


def _get_frame(entry):
    if not isinstance(entry, dict) or entry.get("kind") != "iq-frame":
        raise ValidationError("Expected a connected IQ frame")
    frame = entry.get("value")
    if not isinstance(frame, dict) or frame.get("schema") != SCHEMA:
        raise ValidationError("Invalid IQ frame schema")
    _samples(frame.get("samples"))
    for key in ("frame_id", "source_id", "waveform"):
        if not isinstance(frame.get(key), str) or not frame[key]:
            raise ValidationError(f"Missing IQ {key}")
    if frame["waveform"] not in WAVEFORMS:
        raise ValidationError("Invalid IQ waveform")
    if "receiver_id" not in frame or (frame["receiver_id"] is not None
                                     and not isinstance(frame["receiver_id"], str)):
        raise ValidationError("Invalid IQ receiver_id")
    # The geometry adapter is restricted to the shared, bounded TX carrier
    # and sample-rate ranges; do not accept an arbitrary clock or wavelength.
    for key, low, high in (("sample_rate_hz", 1e3, 1e9), ("carrier_hz", 1e7, 3e11)):
        if (not isinstance(frame.get(key), (int, float)) or isinstance(frame[key], bool)
                or not low <= frame[key] <= high):
            raise ValidationError(f"IQ {key} must be within [{low:g}, {high:g}]")
    try:
        pos = np.asarray(frame.get("position_m"), dtype=float)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValidationError("IQ position must be a bounded finite 3D coordinate") from exc
    if pos.shape != (3,) or not np.isfinite(pos).all() or np.any(np.abs(pos) > 1e4):
        raise ValidationError("IQ position must be a bounded finite 3D coordinate")
    return frame


def _target(node, inputs, ctx):
    entries = inputs.get("iq-in", [])
    if len(entries) != 1:
        raise ValidationError("Geometry propagation needs exactly one connected IQ frame")
    frame = _get_frame(entries[0])
    if frame["receiver_id"] is not None:
        raise ValidationError("An IQ frame already delivered to a receiver cannot be propagated again")
    request = node["params"].get("receiverId")
    if not isinstance(request, str) or not request:
        raise ValidationError("Set receiverId to the ID or name of an IQ receiver")
    matches = [n for n in ctx["nodes"] if n["type"] == "iq-rx"
               and request in (n["id"], n["name"])]
    if len(matches) != 1:
        raise ValidationError("receiverId must resolve to exactly one IQ receiver")
    receiver = matches[0]
    return frame, receiver, np.array(frame["position_m"], dtype=float), _position(receiver)


def _friis(distance, carrier, wavelength):
    """Prevent zero/singular or sub-half-wavelength scalar paths."""
    if not math.isfinite(float(distance)) or distance < wavelength / 2:
        raise ValidationError("Each propagation hop must be at least half a wavelength")
    return 10 ** (-Physics.path_loss_dB(distance, carrier) / 20)


def _deliver(node, frame, receiver, target, channel, distance, wall_loss, model):
    from app.studio import _choice

    delay_mode = _choice(node["params"], "delayMode", "aligned", {"aligned", "integer"})
    true_delay = distance / C
    sample_rate = frame["sample_rate_hz"]
    # Round to nearest sample, with ties rounded forward and no circular wrap.
    delay_samples = math.floor(true_delay * sample_rate + .5) if delay_mode == "integer" else 0
    original = frame["samples"]
    samples = np.zeros_like(original)
    if delay_samples < len(original):
        samples[delay_samples:] = channel * original[:len(original) - delay_samples]
    delivered = {**frame, "position_m": target.tolist(), "receiver_id": receiver["id"]}
    return _frame_output(delivered, samples, **{
        "receiver_id": receiver["id"], "channel_re": float(channel.real),
        "channel_im": float(channel.imag), "channel_gain_db": _dbm(abs(channel) ** 2),
        "distance_m": float(distance), "delay_s": float(true_delay),
        "delay_samples": delay_samples, "delay_model": delay_mode,
        "applied_delay_s": delay_samples / sample_rate,
        "delay_error_s": delay_samples / sample_rate - float(true_delay),
        "wall_loss_db": float(wall_loss), "input_power_dbm": _dbm(_power(original)),
        "output_power_dbm": _dbm(_power(samples)), "model": model,
    })


def _channel(node, inputs, ctx):
    from app.studio import _add_walls

    frame, receiver, source, target = _target(node, inputs, ctx)
    carrier = frame["carrier_hz"]
    wavelength = C / carrier
    distance = float(np.linalg.norm(target - source))
    amplitude = _friis(distance, carrier, wavelength)
    walls = _add_walls(Environment(), ctx["nodes"])
    _, wall_loss = walls.check_line_of_sight(source, target)
    channel = amplitude * 10 ** (-wall_loss / 20) * np.exp(-2j * np.pi * distance / wavelength)
    return _deliver(node, frame, receiver, target, channel, distance, wall_loss,
                    "Single scalar Friis path; geometric carrier phase; native XY-wall attenuation")


def _phase_states(node, inputs, source, receiver, normal, elements, incident, wavelength, bits):
    from app.studio import _choice

    params = node["params"]
    mode = _choice(params, "mode", "focus", {"focus", "uniform", "states", "beam"})
    commands = inputs.get("control-in", [])
    if mode != "beam" and commands:
        raise ValidationError("Use RIS beam mode to consume a connected control input")
    if mode == "focus":
        # Target geometry is deliberately available only in this oracle mode.
        desired = Physics.compute_ris_phases(_position(receiver), elements, source, wavelength)
        phases, states = quantize_uniform_phases(desired, bits)
    elif mode == "uniform":
        state = _number(params, "uniformState", 0, 0, 2**bits - 1, integer=True)
        states = np.full(len(elements), state, dtype=int)
        phases = state_to_phase(states, bits)
    elif mode == "states":
        states = params.get("phaseStates", "")
        if isinstance(states, str):
            if len(states) > 4096:
                raise ValidationError("phaseStates exceeds the bounded state list size")
            try:
                states = json.loads(states)
            except (ValueError, RecursionError) as exc:
                raise ValidationError("phaseStates must be a JSON list of integers") from exc
        if (not isinstance(states, list) or len(states) != len(elements)
                or any(type(s) is not int or not 0 <= s < 2**bits for s in states)):
            raise ValidationError("phaseStates requires one valid integer state per RIS element")
        states = np.array(states, dtype=int)
        phases = state_to_phase(states, bits)
    else:
        if len(commands) != 1 or commands[0].get("kind") != "beam-command":
            raise ValidationError("RIS beam mode requires one connected beam-command")
        command = commands[0].get("value")
        if not isinstance(command, dict) or command.get("angle_reference") != "absolute azimuth":
            raise ValidationError("RIS beam mode requires an absolute-azimuth command")
        if command.get("ris_id") not in (None, node["id"]):
            raise ValidationError("Beam command targets another RIS")
        if command.get("ue_id") not in (None, receiver["id"]):
            raise ValidationError("Beam command targets another receiver")
        azimuth = command.get("azimuth_deg")
        elevation = command.get("elevation_deg", 0)
        for val, bound in ((azimuth, 360), (elevation, 90)):
            if (not isinstance(val, (int, float)) or isinstance(val, bool)
                    or not math.isfinite(val) or abs(val) > bound):
                raise ValidationError("Beam-command azimuth/elevation must be finite degrees in range")
        az, el = np.deg2rad([azimuth, elevation])
        direction = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
        if np.dot(direction, normal) <= 1e-12:
            raise ValidationError("Commanded beam must point in front of the RIS")
        # Exact spherical illumination + far-field outgoing direction. No actual
        # receiver position enters the steering law; only the channel uses it.
        relative_path = incident - (elements - _position(node)) @ direction
        desired = 2 * np.pi / wavelength * (relative_path - relative_path[0])
        phases, states = quantize_uniform_phases(desired, bits)
    return mode, phases, states


def _ris(node, inputs, ctx):
    from app.studio import _add_walls

    frame, receiver, source, target = _target(node, inputs, ctx)
    params = node["params"]
    carrier = frame["carrier_hz"]
    wavelength = C / carrier
    side = _number(params, "arraySize", 8, 2, 16, integer=True)
    bits = _number(params, "bits", 1, 1, 4, integer=True)
    spacing = wavelength * _number(params, "spacingLambda", .5, .1, 1)
    angle = math.radians(_number(params, "normalAngle", 180, -360, 360))
    efficiency = _number(params, "efficiency", 1, 0, 1)
    panel = _position(node)
    normal = np.array([math.cos(angle), math.sin(angle), 0.])
    if min(np.dot(source - panel, normal), np.dot(target - panel, normal)) <= 1e-12:
        raise ValidationError("Source and receiver must both be in front of the RIS reflecting plane")
    tangent = np.array([-math.sin(angle), math.cos(angle), 0.])
    # Rotate the native centered XY array into a vertical plane, preserving
    # native row-major ordering (row along tangent, column along +z).
    grid = square_planar_grid(side, spacing)
    elements = panel + grid[:, 0, None] * tangent + grid[:, 1, None] * np.array([0., 0., 1.])
    incident = np.linalg.norm(elements - source, axis=1)
    outgoing = np.linalg.norm(elements - target, axis=1)
    gain = np.array([_friis(d, carrier, wavelength) for d in incident])
    gain *= np.array([_friis(d, carrier, wavelength) for d in outgoing])
    mode, phases, states = _phase_states(node, inputs, source, receiver, normal, elements,
                                         incident, wavelength, bits)
    walls = _add_walls(Environment(), ctx["nodes"])
    _, loss_in = walls.check_line_of_sight(source, panel)
    _, loss_out = walls.check_line_of_sight(panel, target)
    lengths = incident + outgoing
    element_channels = (efficiency * 10 ** (-(loss_in + loss_out) / 20) * gain
                        * np.exp(1j * (phases - 2 * np.pi * lengths / wavelength)))
    channel = np.sum(element_channels)
    center_distance = float(np.linalg.norm(panel - source) + np.linalg.norm(target - panel))
    result, summary = _deliver(
        node, frame, receiver, target, channel, center_distance, loss_in + loss_out,
        "Ideal isotropic scalar spherical two-hop Friis sum; quantized reflection states; "
        "native XY center-ray wall losses and common center-path envelope delay; not full-wave")
    summary.update(array_side=side, element_count=side**2, phase_bits=bits,
                   phase_states=states.tolist(), phase_radians=phases.tolist(), mode=mode,
                   oracle_focus=mode == "focus", amplitude_efficiency=efficiency,
                   spacing_m=spacing, normal_angle_deg=math.degrees(angle),
                   path_delay_min_s=float(np.min(lengths) / C),
                   path_delay_max_s=float(np.max(lengths) / C),
                   wall_loss_incident_db=float(loss_in), wall_loss_outgoing_db=float(loss_out),
                   element_channels=element_channels)
    return result, summary


def _combine(node, inputs, ctx):
    entries = inputs.get("iq-in", [])
    if not 2 <= len(entries) <= _MAX_BRANCHES:
        raise ValidationError("IQ Combine requires 2–8 coherent branches")
    frames = [_get_frame(entry) for entry in entries]
    first = frames[0]
    if first["receiver_id"] is None:
        raise ValidationError("IQ Combine requires branches delivered to the same receiver")
    keys = ("frame_id", "source_id", "sample_rate_hz", "carrier_hz", "receiver_id", "waveform")
    if any(any(frame[key] != first[key] for key in keys)
           or len(frame["samples"]) != len(first["samples"])
           or not np.array_equal(frame["position_m"], first["position_m"])
           for frame in frames[1:]):
        raise ValidationError("Coherent IQ branches must have the same frame, source, carrier, sample rate, "
                              "length, waveform and receiver location")
    # A shared frame index/time origin and rate are mandatory; the branch
    # channels apply their own causal padding before coherent summation.
    samples = np.sum(np.stack([frame["samples"] for frame in frames]), axis=0)
    output_power = _power(samples)
    return _frame_output(first, samples, **{
        "branches": len(frames), "receiver_id": first["receiver_id"],
        "input_power_sum_mw": sum(_power(frame["samples"]) for frame in frames),
        "output_power_mw": output_power, "output_power_dbm": _dbm(output_power),
        "model": "Coherent unnormalized complex sample summation; not independent power addition",
    })


PORTS = {
    "iq-channel": ({"iq-in": "iq"}, {"iq-out": "iq"}),
    "iq-ris": ({"iq-in": "iq", "control-in": "control"}, {"iq-out": "iq"}),
    "iq-combine": ({"iq-in": "iq"}, {"iq-out": "iq"}),
}
HANDLERS = {"iq-channel": _channel, "iq-ris": _ris, "iq-combine": _combine}
FAN_IN = {("iq-combine", "iq-in")}
OPTIONAL_INPUTS = {("iq-ris", "control-in")}
HEAVY = set()

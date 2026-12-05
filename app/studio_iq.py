"""Bounded complex-baseband frames and pilot-aided SISO receiver adapters.

An IQ sample has units sqrt(mW); channel transfer coefficients are dimensionless.
A separate wired reference carries the transmitter's pilots and payload bits.
The receiver uses aligned pilots to estimate CSI, and only then reads payload
truth to evaluate a hard decision and EVM. No channel coefficient is a receiver
input. This is a finite, synchronous simulation, not a hardware modem.
"""
import hashlib
import json
import math

import numpy as np

from app.studio_graph_rf import _artifact, _one
from app.validators import ValidationError
from core.signal_processor import Modulator
from core.waveform import OFDMConfig, OFDMReceiver, calculate_papr

SCHEMA = "waveflow-iq-v1"
REFERENCE_SCHEMA = "waveflow-iq-reference-v1"
MAX_SAMPLES = 8192
MAX_TAPS = 64
MAX_AMPLITUDE = 1e12
WAVEFORMS = {"qpsk", "16qam", "ofdm-qpsk"}


def _number(params, names, default, minimum, maximum, integer=False):
    from app.studio import _number as validated_number
    try:
        return validated_number(params, names, default, minimum, maximum, integer=integer)
    except OverflowError as exc:
        key = names if isinstance(names, str) else names[0]
        raise ValidationError(f"{key} must be between {minimum} and {maximum}") from exc


def _rng(node, ctx, stream):
    """Local deterministic RNG; adding or reordering other nodes has no effect."""
    seed = _number(ctx["settings"], "seed", 0, 0, 2**32 - 1, integer=True)
    key = json.dumps([seed, node["id"], stream, ctx.get("tick", 0)], separators=(",", ":"))
    digest = hashlib.sha256(key.encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:16], "big"))


def _samples(value, name="IQ samples"):
    if (not isinstance(value, np.ndarray) or value.ndim != 1
            or value.dtype.kind != "c" or not 1 <= value.size <= MAX_SAMPLES
            or not np.isfinite(value).all()
            or np.max(np.abs(value.real)) > MAX_AMPLITUDE
            or np.max(np.abs(value.imag)) > MAX_AMPLITUDE
            or np.max(np.abs(value)) > MAX_AMPLITUDE):
        raise ValidationError(f"{name} must be a finite complex 1D array of 1–{MAX_SAMPLES} bounded samples")
    return value


def _frame(node, inputs):
    frame = _one(node, inputs, "iq-in", {"iq-frame"})["value"]
    if not isinstance(frame, dict) or frame.get("schema") != SCHEMA:
        raise ValidationError(f"IQ input requires a {SCHEMA} frame")
    _samples(frame.get("samples"))
    return frame


def _power(samples):
    return float(np.mean(np.abs(samples)**2))


def _dbm(power):
    # Zero power has no finite dBm representation.
    return 10 * math.log10(power) if power > 0 else None


def _frame_output(frame, samples, **summary):
    samples = _samples(samples)
    power = _power(samples)
    return {"iq-out": _artifact("iq-frame", {**frame, "samples": samples})}, {
        "sample_count": len(samples), "power_mw": power, "power_dbm": _dbm(power), **summary,
    }


def _tx(node, inputs, ctx):
    from app.studio import _choice
    p = node["params"]
    waveform = _choice(p, "waveform", "qpsk", WAVEFORMS)
    carrier_hz = _number(p, ["freqGHz", "frequencyGHz", "frequency_GHz"], 5.8, 0.01, 300) * 1e9
    sample_rate_hz = _number(p, "sampleRateMHz", 1, 0.001, 1000) * 1e6
    power_dbm = _number(p, "powerDbm", 20, -100, 40)
    rng = _rng(node, ctx, "iq-tx")
    modem = Modulator("16QAM" if waveform == "16qam" else "QPSK")

    if waveform == "ofdm-qpsk":
        n = _number(p, "subcarriers", 64, 4, 1024, integer=True)
        cp = _number(p, "cpSamples", 16, 0, n, integer=True)
        count = _number(p, "ofdmSymbols", 4, 1, MAX_SAMPLES, integer=True)
        if (count + 1) * (n + cp) > MAX_SAMPLES:
            raise ValidationError(f"OFDM frame exceeds {MAX_SAMPLES} samples including pilot and CP")
        pilot_count, payload_count = n, n * count
        layout = {"subcarriers": n, "cp_samples": cp, "ofdm_symbols": count}
    else:
        pilot_count = _number(p, "pilotSymbols", 16, 1, MAX_SAMPLES, integer=True)
        payload_count = _number(p, "payloadSymbols", 128, 1, MAX_SAMPLES, integer=True)
        if pilot_count + payload_count > MAX_SAMPLES:
            raise ValidationError(f"Single-carrier frame exceeds {MAX_SAMPLES} samples including pilots")
        layout = {}

    pilot_bits = rng.integers(0, 2, size=pilot_count * modem.bits_per_symbol)
    payload_bits = rng.integers(0, 2, size=payload_count * modem.bits_per_symbol)
    pilots = modem.modulate(pilot_bits)
    payload = modem.modulate(payload_bits)
    symbols = np.concatenate((pilots, payload))
    if waveform == "ofdm-qpsk":
        # Native OFDM receiver performs fft/N; pair it with the corresponding
        # ifft*N normalization, a full-band pilot, then payload-only OFDM symbols.
        td = np.fft.ifft(symbols.reshape(count + 1, n), axis=1) * n
        symbols = np.concatenate((td[:, -cp:], td), axis=1).ravel() if cp else td.ravel()

    tx_scale = math.sqrt(10**(power_dbm / 10) / _power(symbols))
    samples = _samples(symbols * tx_scale)
    metadata = {"source_id": node["id"], "sample_rate_hz": sample_rate_hz,
                "carrier_hz": carrier_hz, "waveform": waveform}
    # Bind the reference to the actual transmitted frame, including its layout
    # and power, so same-size but different transmitted frames cannot be swapped.
    identity = {**metadata, "tx_scale": tx_scale, "pilot_count": pilot_count,
                "payload_symbol_count": payload_count, **layout}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode())
    digest.update(pilot_bits.astype("uint8").tobytes())
    digest.update(payload_bits.astype("uint8").tobytes())
    metadata["frame_id"] = digest.hexdigest()
    frame = {"schema": SCHEMA, **metadata, "samples": samples,
             "position_m": [node["x"], node["y"], node["z"]], "receiver_id": None}
    reference = {"schema": REFERENCE_SCHEMA, **metadata, **layout,
                 "pilot_symbols": pilots * tx_scale, "payload_bits": payload_bits,
                 "tx_scale": tx_scale, "pilot_count": pilot_count,
                 "payload_symbol_count": payload_count}
    out, summary = _frame_output(frame, samples, waveform=waveform,
                                 sample_rate_hz=sample_rate_hz, carrier_hz=carrier_hz,
                                 pilot_count=pilot_count, payload_symbol_count=payload_count,
                                 papr_db=float(calculate_papr(samples)))
    out["ref-out"] = _artifact("reference", reference)
    return out, summary


def _gain(node, inputs, ctx):
    frame = _frame(node, inputs)
    gain_db = _number(node["params"], "gainDb", 0, -100, 100)
    return _frame_output(frame, frame["samples"] * 10**(gain_db / 20), gain_db=gain_db)


def _filter(node, inputs, ctx):
    frame = _frame(node, inputs)
    raw = node["params"].get("taps", "[[1,0]]")
    if not isinstance(raw, str) or len(raw) > 8192:
        raise ValidationError("FIR taps must be a bounded JSON string of [real, imag] pairs")
    try:
        pairs = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValidationError("Invalid FIR taps JSON") from exc
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_TAPS:
        raise ValidationError(f"FIR taps require 1–{MAX_TAPS} complex coefficients")
    if any(not isinstance(pair, list) or len(pair) != 2 or
           any(type(v) not in (float, int) or not -100 <= v <= 100 for v in pair)
           for pair in pairs):
        raise ValidationError("FIR tap coefficients must be finite [real, imag] pairs in [-100, 100]")
    taps = np.array([complex(*pair) for pair in pairs])
    samples = frame["samples"]
    filtered = np.convolve(samples, taps)[:len(samples)]
    return _frame_output(frame, filtered, tap_count=len(taps),
                         model_scope="Causal FIR with zero initial state; output truncated to frame length")


def _noise(node, inputs, ctx):
    frame = _frame(node, inputs)
    noise_dbm = _number(node["params"], "noiseDbm", -95, -180, 40)
    rng = _rng(node, ctx, "iq-noise")
    power_mw = 10**(noise_dbm / 10)
    n = len(frame["samples"])
    # Circular complex AWGN: variance power_mw/2 per real dimension.
    noise = math.sqrt(power_mw / 2) * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    return _frame_output(frame, frame["samples"] + noise, noise_dbm=noise_dbm,
                         noise_power_mw=power_mw, empirical_noise_power_mw=_power(noise))


def _ofdm_receiver(reference):
    n, cp = reference["subcarriers"], reference["cp_samples"]
    fs = reference["sample_rate_hz"]
    config = OFDMConfig(bandwidth=fs, num_subcarriers=n, num_pilot_subcarriers=n,
                        cyclic_prefix_ratio=cp / n, sampling_rate=fs,
                        center_frequency=reference["carrier_hz"])
    # A discrete frame has exact integer sample counts; prevent a floating-point
    # roundoff in OFDMConfig's continuous-time conversion from dropping a sample.
    config.samples_per_symbol, config.samples_cp = n, cp
    return OFDMReceiver(config)


def _rx(node, inputs, ctx):
    frame = _frame(node, inputs)
    ref = _one(node, inputs, "ref-in", {"reference"})["value"]
    matching_fields = ("frame_id", "source_id", "waveform", "sample_rate_hz", "carrier_hz")
    if (not isinstance(ref, dict) or ref.get("schema") != REFERENCE_SCHEMA
            or any(k not in frame or k not in ref or frame[k] != ref[k] for k in matching_fields)):
        raise ValidationError("IQ frame/reference mismatch: wire the corresponding transmitter reference")
    if frame.get("receiver_id") not in (None, node["id"]):
        raise ValidationError("IQ frame receiver_id must match the target receiver")
    samples = frame["samples"]
    pilots = _samples(ref["pilot_symbols"], "Reference pilots")
    tx_scale = ref["tx_scale"]
    if not isinstance(tx_scale, (int, float)) or not math.isfinite(tx_scale) or tx_scale <= 0:
        raise ValidationError("Invalid reference transmit scale")

    waveform = frame["waveform"]
    if waveform == "ofdm-qpsk":
        n, cp, count = ref["subcarriers"], ref["cp_samples"], ref["ofdm_symbols"]
        if len(pilots) != n or len(samples) != (count + 1) * (n + cp):
            raise ValidationError("OFDM frame/reference length mismatch")
        freq = _ofdm_receiver(ref).remove_cp_and_fft(samples)
        # Full-band pilot only; hold that estimate fixed for all payload symbols.
        csi = freq[0] / pilots
        received = freq[1:]
    elif waveform in WAVEFORMS:
        pilot_count, payload_count = ref["pilot_count"], ref["payload_symbol_count"]
        if pilot_count != len(pilots) or len(samples) != pilot_count + payload_count:
            raise ValidationError("Single-carrier frame/reference length mismatch")
        # Scalar complex least squares using the transmitted pilot values in
        # sqrt(mW), so the estimated coefficient is physically dimensionless.
        csi = np.array([np.vdot(pilots, samples[:pilot_count]) / np.vdot(pilots, pilots)])
        received = samples[pilot_count:]
    else:
        raise ValidationError("Unsupported IQ waveform")

    if not np.isfinite(csi).all() or np.any(np.abs(csi) < 1e-15):
        raise ValidationError("Pilot CSI is zero/too small or nonfinite; zero-forcing equalization unavailable")
    equalized = _samples((received / csi / tx_scale).ravel(), "Equalized symbols")
    # Payload truth is deliberately not accessed by the estimator/equalizer.
    modem = Modulator("16QAM" if waveform == "16qam" else "QPSK")
    decoded_bits, _ = modem.demodulate(equalized)
    truth = ref["payload_bits"]
    if (not isinstance(truth, np.ndarray) or truth.ndim != 1 or truth.dtype.kind not in "iu"
            or len(truth) != len(decoded_bits) or not np.isin(truth, (0, 1)).all()):
        raise ValidationError("Reference payload bits do not match received payload")
    ideal = modem.modulate(truth)
    ber = float(np.mean(decoded_bits != truth))
    evm = math.sqrt(_power(equalized - ideal) / _power(ideal))
    # EVM-derived approximation, not independent noise measurement. A perfectly
    # recovered frame has no finite SNR in this convention.
    evm_snr_db = -20 * math.log10(evm) if evm > 0 else None
    power_mw = _power(samples)
    summary = {"ber": ber, "evm_rms": evm, "evm_snr_db": evm_snr_db,
               "received_power_dbm": _dbm(power_mw), "received_power_mw": power_mw,
               "papr_db": float(calculate_papr(samples)) if power_mw > 0 else None,
               "bits_compared": len(truth), "sample_count": len(samples), "waveform": waveform}
    value = {**summary, "frame_id": frame["frame_id"], "source_id": frame["source_id"],
             "receiver_id": node["id"], "estimated_csi": csi, "equalized_symbols": equalized,
             "received_symbols": received.ravel(), "estimator": "pilot-only-ls",
             "model_scope": "Aligned SISO frame; pilot-only CSI, static channel, zero-forcing; "
                            "EVM SNR proxy, no blind timing, no perfect CSI"}
    columns = ["subcarrier_index", "csi_re", "csi_im", "csi_mag", "csi_phase_rad"]
    dataset = {"schema": "waveflow-ml-v1", "columns": columns,
               "rows": [[i, float(h.real), float(h.imag), float(abs(h)), float(np.angle(h))]
                        for i, h in enumerate(csi)],
               "source_kind": "synthetic",
               "provenance": {"mode": "iq-pilot-csi", "frame_id": frame["frame_id"],
                              "labelled": False,
                              "description": "Pilot-estimated synthetic CSI; rows share one frame, not independent channel trials"}}
    return {"sensor-out": _artifact("iq-measurement", value),
            "data-out": _artifact("dataset", dataset)}, summary


PORTS = {
    "iq-tx": ({}, {"iq-out": "iq", "ref-out": "reference"}),
    "iq-gain": ({"iq-in": "iq"}, {"iq-out": "iq"}),
    "iq-filter": ({"iq-in": "iq"}, {"iq-out": "iq"}),
    "iq-noise": ({"iq-in": "iq"}, {"iq-out": "iq"}),
    "iq-rx": ({"iq-in": "iq", "ref-in": "reference"}, {"sensor-out": "sensor", "data-out": "sensor"}),
}
HANDLERS = {"iq-tx": _tx, "iq-gain": _gain, "iq-filter": _filter,
            "iq-noise": _noise, "iq-rx": _rx}
FAN_IN = set()
OPTIONAL_INPUTS = set()
HEAVY = set()

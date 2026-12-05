"""Small NumPy GNN reproduction of the *method* in Nazar et al. (Sensors 2025).

This is a synthetic block-fading experiment, not a reproduction of KITTI/SFA3D
detections or of the paper's training architecture/curves. All weights are fitted
on training scenes by differentiating the downlink sum-rate. At inference only
decorrelated noisy pilots, optionally noisy (synthetic) locations, are used.

Channels follow Eqs. 1–12 with explicit dB-to-amplitude conversion. We normalize
channels to receiver noise and power budget for stable gradients, algebraically
equivalent to the physical-power SINR. Eqs. 13–21 define the objective and pilots.
"""
import hashlib
import math

import numpy as np

from app.validators import ValidationError

_SOURCE = {
    "title": "Revolutionizing RIS Networks: LiDAR-Based Data-Driven Approach to Enhance RIS Beamforming",
    "authors": "Nazar, Selim, Qiao",
    "year": 2025,
    "doi": "10.3390/s25010075",
    "url": "https://www.mdpi.com/1424-8220/25/1/75",
    "equations": "1–21; Section 3.2; Table 1; Table 2",
    "status": "Synthetic implementation of equations and GNN principles, not published-curve replication",
}


def _cn(rng, shape):
    return (rng.standard_normal(shape) + 1j * rng.standard_normal(shape)) / np.sqrt(2.0)


def _path_amplitude(d, intercept, exponent_db):
    """Positive path LOSS in dB -> complex-amplitude attenuation."""
    return 10.0 ** (-(intercept + exponent_db * np.log10(np.maximum(d, 1.0))) / 20.0)


def _position(node):
    return np.array([node[key] for key in ("x", "y", "z")], dtype=float)


def _channels(rng, positions, bs, ris, m, n, k, pd_dbm, noise_dbm):
    """Returns normalized reciprocal hd[B,U,M], hr[B,U,N], G[B,N,M]."""
    b, u, _ = positions.shape
    side = math.isqrt(n)
    iy, iz = np.arange(n) % side, np.arange(n) // side
    # Steering conventions from Eqs. 3, 8, 9 (2*pi*d/lambda = 1).
    delta_ru = positions - ris
    d_ru = np.linalg.norm(delta_ru, axis=-1)
    unit_ru = delta_ru / np.maximum(d_ru[..., None], 1.0)
    a_ru = np.exp(1j * (unit_ru[..., 1, None] * iy + unit_ru[..., 2, None] * iz))
    d_br = float(np.linalg.norm(bs - ris))
    unit_br = (bs - ris) / max(d_br, 1.0)
    a_br_ris = np.exp(1j * (iy * unit_br[1] + iz * unit_br[2]))
    a_br_bs = np.exp(-1j * np.arange(m) * unit_br[0])
    G_los = a_br_ris.conj()[:, None] * a_br_bs[None, :]
    d_bu = np.linalg.norm(positions - bs, axis=-1)
    los = np.sqrt(k / (1 + k))
    nlos = np.sqrt(1 / (1 + k))
    hd = _path_amplitude(d_bu, 32.6, 36.7)[..., None] * _cn(rng, (b, u, m))
    hr = _path_amplitude(d_ru, 30, 22)[..., None] * (
        los * a_ru + nlos * _cn(rng, (b, u, n)))
    G = _path_amplitude(d_br, 30, 22) * (los * G_los + nlos * _cn(rng, (b, n, m)))
    # Physical W has sqrt(Pd) times the network's normalized precoder.
    # Normalized hd and G include sqrt(Pd/noise), so noise variance = 1.
    scale = 10 ** ((pd_dbm - noise_dbm) / 20)
    return hd * scale, hr, G * scale


def _effective(hd, hr, G, v):
    """h_k^T = hd_k^T + (G diag(hr_k) v)^T, no extra conjugation."""
    return hd + (hr * v[:, None, :]) @ G


def _pilots(rng, hd, hr, G, masks, users, pd_dbm, pu_dbm):
    """Eq. 19 decorrelated DFT pilot samples for masks fixed within each subframe.

    Independent complex Gaussian errors are equivalent in distribution to explicitly
    transmitting orthogonal length-U pilots then dividing the correlation by U.
    Noise variance in the normalized channel units is Pd / (Pu * U).
    """
    signals = np.stack([_effective(hd, hr, G, np.broadcast_to(mask, (len(hd), len(mask))))
                        for mask in masks], axis=2)
    noise_scale = 10 ** ((pd_dbm - pu_dbm) / 20) / np.sqrt(users)
    return signals + noise_scale * _cn(rng, signals.shape)


def _dataset(rng, count, anchors, bs, ris, masks, m, n, k, pd, pu, noise,
             position_jitter, location_noise):
    positions = anchors[None, :, :] + rng.uniform(-position_jitter, position_jitter,
                                                 (count, len(anchors), 3))
    hd, hr, G = _channels(rng, positions, bs, ris, m, n, k, pd, noise)
    pilot = _pilots(rng, hd, hr, G, masks, len(anchors), pd, pu)
    observed = positions + rng.normal(0, location_noise, positions.shape)
    feat = np.concatenate((pilot.real.reshape(count, len(anchors), -1),
                           pilot.imag.reshape(count, len(anchors), -1), observed - ris), axis=-1)
    return {"features": feat, "hd": hd, "hr": hr, "G": G, "positions": positions,
            "observed_positions": observed, "pilots": pilot}


def _fingerprint(dataset):
    """Stable diagnostic of the generated features and channels, not a security ID."""
    checksum = hashlib.sha256()
    for key in ("positions", "observed_positions", "pilots", "hd", "hr", "G"):
        checksum.update(np.ascontiguousarray(dataset[key], dtype=np.complex128).tobytes())
    return checksum.hexdigest()


def _init_network(rng, dim, m, n, hidden=24):
    def matrix(a, b, scale=1.0):
        return rng.normal(0, scale / np.sqrt(a), (a, b))
    return {
        "W1": matrix(dim, hidden), "b1": np.zeros(hidden),
        "W2": matrix(2 * hidden, hidden), "b2": np.zeros(hidden),
        "Ww": matrix(hidden, 2 * m, 0.75), "bw": np.zeros(2 * m),
        "Wv": matrix(hidden, n, 0.5), "bv": np.zeros(n),
    }


def _forward(x, p):
    """Shared user encoder, full-graph mean message, shared user/RIS heads.

    W: [B,M,U], equivariant in user columns.
    v: [B,N], invariant to permutations of input users.
    """
    h1 = np.tanh(x @ p["W1"] + p["b1"])
    message = np.broadcast_to(h1.mean(axis=1, keepdims=True), h1.shape)
    combo = np.concatenate((h1, message), axis=-1)
    h2 = np.tanh(combo @ p["W2"] + p["b2"])
    readout = h2.mean(axis=1)
    uv = h2 @ p["Ww"] + p["bw"]
    real, imag = np.split(uv, 2, axis=-1)
    raw = (real + 1j * imag).swapaxes(1, 2)
    norm = np.sqrt(np.sum(np.abs(raw) ** 2, axis=(1, 2), keepdims=True))
    # epsilon protects degenerate inputs; inequality on power remains satisfied.
    safe_norm = np.maximum(norm, 1e-12)
    W = raw / safe_norm
    v = np.exp(1j * (readout @ p["Wv"] + p["bv"]))
    return W, v, (x, h1, combo, h2, readout, raw, norm, safe_norm)


def _rates(H, W):
    """Per-user SINR including the interference from every other user, noise=1."""
    z = H @ W
    p = np.abs(z) ** 2
    u = p.shape[-1]
    own = p.diagonal(axis1=1, axis2=2)
    # Sum off-diagonal terms directly: avoids catastrophic cancellation.
    interf = 1.0 + (p * (1 - np.eye(u))).sum(axis=2)
    return np.log2(1 + own / interf), z, interf


def _objective(x, p, hd, hr, G, gradient=False):
    W, v, cache = _forward(x, p)
    H = _effective(hd, hr, G, v)
    rates, z, interf = _rates(H, W)
    if not gradient:
        return rates, W, v, H
    # Maximize mean over scenes of sum_u log2(1+SINR_u). For real-valued
    # J define complex gradients by dJ=Re(sum conj(grad)*dX).
    b, u, _ = H.shape
    own = np.abs(z.diagonal(axis1=1, axis2=2)) ** 2
    total = interf + own
    g_power = (1 / total[..., None] - (1 - np.eye(u)) / interf[..., None]) / (b * np.log(2.0))
    gz = 2 * g_power * z
    gw = H.conj().swapaxes(1, 2) @ gz
    gh = gz @ W.conj().swapaxes(1, 2)
    gv = np.sum(hr.conj() * (gh @ G.conj().swapaxes(1, 2)), axis=1)
    dphase = (gv.conj() * (1j * v)).real

    x, h1, combo, h2, readout, raw, norm, safe_norm = cache
    overlap = np.sum((raw.conj() * gw).real, axis=(1, 2), keepdims=True)
    g_raw = gw / safe_norm - np.where(norm > 1e-12, raw * overlap / safe_norm**3, 0)
    guv = np.concatenate((g_raw.real.swapaxes(1, 2), g_raw.imag.swapaxes(1, 2)), axis=-1)
    grads = {
        "Ww": h2.reshape(-1, h2.shape[-1]).T @ guv.reshape(-1, guv.shape[-1]),
        "bw": guv.sum(axis=(0, 1)),
        "Wv": readout.T @ dphase,
        "bv": dphase.sum(axis=0),
    }
    gh2 = guv @ p["Ww"].T + (dphase @ p["Wv"].T)[:, None, :] / u
    gpre2 = gh2 * (1 - h2**2)
    grads["W2"] = combo.reshape(-1, combo.shape[-1]).T @ gpre2.reshape(-1, gpre2.shape[-1])
    grads["b2"] = gpre2.sum(axis=(0, 1))
    glocal, gmessage = np.split(gpre2 @ p["W2"].T, 2, axis=-1)
    gh1 = glocal + gmessage.mean(axis=1, keepdims=True)
    gpre1 = gh1 * (1 - h1**2)
    grads["W1"] = x.reshape(-1, x.shape[-1]).T @ gpre1.reshape(-1, gpre1.shape[-1])
    grads["b1"] = gpre1.sum(axis=(0, 1))
    return rates, grads


def _fit(x, ds, initial, orders, epochs):
    """Mini-batch Adam ascent on training scenes only; fixed schedule, no test tuning."""
    p = {k: v.copy() for k, v in initial.items()}
    means = {k: np.zeros_like(v) for k, v in p.items()}
    squares = {k: np.zeros_like(v) for k, v in p.items()}
    hd, hr, G = ds["hd"], ds["hr"], ds["G"]
    history = [float(_objective(x, p, hd, hr, G)[0].sum(axis=1).mean())]
    steps = 0
    for epoch in range(epochs):
        for i in range(0, len(x), 32):
            idx = orders[epoch][i:i + 32]
            _, grads = _objective(x[idx], p, hd[idx], hr[idx], G[idx], gradient=True)
            gradnorm = np.sqrt(sum(np.sum(g**2) for g in grads.values()))
            clip = min(1.0, 5.0 / max(gradnorm, 1e-12))
            steps += 1
            rate = 0.006 * (0.4 + 0.6 * (1 - epoch / max(epochs, 1)))
            for name, g in grads.items():
                g = clip * g
                means[name] = 0.9 * means[name] + 0.1 * g
                squares[name] = 0.999 * squares[name] + 0.001 * g**2
                p[name] += rate * (means[name] / (1 - 0.9**steps)) / (
                    np.sqrt(squares[name] / (1 - 0.999**steps)) + 1e-8)
        history.append(float(_objective(x, p, hd, hr, G)[0].sum(axis=1).mean()))
    return p, history


def _test_stats(rates, W, v):
    return {
        "mean_sum_rate_bps_hz": float(rates.sum(axis=1).mean()),
        "mean_min_rate_bps_hz": float(rates.min(axis=1).mean()),
        "min_observed_user_rate_bps_hz": float(rates.min()),
        "mean_user_rate_bps_hz": float(rates.mean()),
        "max_power_fraction": float(np.max(np.sum(np.abs(W)**2, axis=(1, 2)))),
        "max_power_excess": float(max(0, np.max(np.sum(np.abs(W)**2, axis=(1, 2))) - 1)),
        "max_unit_modulus_error": float(np.max(np.abs(np.abs(v) - 1))),
    }


def _complex_parts(a):
    return {"real": a.real.tolist(), "imag": a.imag.tolist()}


def _artifact(rates, W, v, H):
    """One held-out scene, enough to independently calculate every reported rate."""
    return {
        "precoder_normalized": _complex_parts(W[0]),
        "ris_coefficients": _complex_parts(v[0]),
        "effective_channel_normalized": _complex_parts(H[0]),
        "rate_bps_hz": rates[0].tolist(),
        "normalized_noise_variance": 1.0,
    }


def _permutation_errors(x, p, W, v):
    perm = np.arange(x.shape[1])[::-1]
    permW, permv, _ = _forward(x[:, perm, :], p)
    return float(np.max(np.abs(permW - W[:, :, perm]))), float(np.max(np.abs(permv - v)))


def evaluate_nazar_gnn(data):
    """Train/evaluate the channel-aware GNN on an explicit scene project."""
    from app.studio import _number, _project, _select

    nodes, _, settings, selection = _project(data)
    bs_name, ris_name = (_select(nodes, selection, kind) for kind in ("ap", "ris"))
    bs = _position(next(node for node in nodes if node["name"] == bs_name))
    ris = _position(next(node for node in nodes if node["name"] == ris_name))
    users = [node for node in nodes if node["type"] == "ue"]
    u = len(users)
    if not 2 <= u <= 8:
        raise ValidationError("Nazar GNN requires 2–8 UE nodes")
    anchors = np.stack([_position(node) for node in users])
    if np.linalg.norm(bs - ris) < 1:
        raise ValidationError("Nazar GNN BS to RIS distance must be at least 1 m")
    m = _number(settings, "gnn_antennas", 8, 2, 8, integer=True)
    n = _number(settings, "gnn_elements", 100, 4, 100, integer=True)
    if math.isqrt(n)**2 != n:
        raise ValidationError("gnn_elements must be a perfect square for the square yz RIS array")
    L = _number(settings, "gnn_pilots", 3*u, u, 40, integer=True)
    if L % u:
        raise ValidationError("gnn_pilots must be divisible by the number of users (orthogonal pilot slots)")
    seed = _number(settings, "seed", 42, 0, 2**32-1, integer=True)
    epochs = _number(settings, "gnn_epochs", 60, 1, 120, integer=True)
    train_n = _number(settings, "gnn_train_scenes", 128, 16, 256, integer=True)
    test_n = _number(settings, "gnn_test_scenes", 32, 8, 128, integer=True)
    pd = _number(settings, "gnn_downlink_dbm", 20, -10, 40)
    pu = _number(settings, "gnn_uplink_dbm", 5, -10, 40)
    noise = _number(settings, "gnn_noise_dbm", -100, -120, -60)
    k = _number(settings, "gnn_rician_k", 10, 0, 100)
    loc_noise = _number(settings, "gnn_location_noise_m", 0.25, 0, 10)
    jitter = _number(settings, "gnn_position_jitter_m", 12, 0, 100)
    # Independent streams ensure held-out generation does not depend on training count/epochs.
    train_seed, test_seed, mask_seed, init_seed, order_seed = np.random.SeedSequence(seed).spawn(5)
    masks = np.exp(1j * np.random.default_rng(mask_seed).uniform(-np.pi, np.pi, (L // u, n)))
    args = (anchors, bs, ris, masks, m, n, k, pd, pu, noise, jitter, loc_noise)
    train = _dataset(np.random.default_rng(train_seed), train_n, *args)
    test = _dataset(np.random.default_rng(test_seed), test_n, *args)
    train_hash, test_hash = _fingerprint(train), _fingerprint(test)
    # Feature scaler is fitted only on train; no held-out targets or locations are fit.
    mu = train["features"].mean(axis=(0, 1))
    scale = np.maximum(train["features"].std(axis=(0, 1)), 1e-8)
    x_train = (train["features"] - mu) / scale
    x_test = (test["features"] - mu) / scale
    x_train_no, x_test_no = x_train.copy(), x_test.copy()
    x_train_no[..., -3:] = 0
    x_test_no[..., -3:] = 0
    initial = _init_network(np.random.default_rng(init_seed), x_train.shape[-1], m, n)
    order_rng = np.random.default_rng(order_seed)
    orders = [order_rng.permutation(train_n) for _ in range(epochs)]
    fits = []
    for name, tr, te in (("Pilots + location", x_train, x_test),
                         ("Pilots only", x_train_no, x_test_no)):
        model, curve = _fit(tr, train, initial, orders, epochs)
        output = _objective(te, model, test["hd"], test["hr"], test["G"])
        rates, W, v, H = output
        ew, ev = _permutation_errors(te, model, W, v)
        fits.append({
            "name": name, "curve": curve, "rates": rates,
            "stats": {**_test_stats(rates, W, v),
                      "initial_train_sum_rate_bps_hz": curve[0],
                      "final_train_sum_rate_bps_hz": curve[-1],
                      "weight_change_l2": float(np.sqrt(sum(
                          np.sum((model[key] - initial[key])**2) for key in model))),
                      "precoder_permutation_error": ew, "ris_permutation_error": ev},
            "artifact": _artifact(*output),
        })
    with_loc, no_loc = fits
    sw, sn = (item["stats"]["mean_sum_rate_bps_hz"] for item in fits)
    mw, mn = (item["stats"]["mean_min_rate_bps_hz"] for item in fits)
    # Per-scene paired gains from exactly the same held-out channel/noise realizations.
    paired = with_loc["rates"].sum(axis=1) - no_loc["rates"].sum(axis=1)
    gain = 100 * (sw - sn) / sn if sn > 0 else None
    rows = [{"model": item["name"], **item["stats"]} for item in fits]
    trace = [{"x": i, "y": value, "pilot_only": no_loc["curve"][i]}
             for i, value in enumerate(with_loc["curve"])]
    source = {**_SOURCE, "table2_location_vs_pilot_only_gain_percent": {
        "downlink_power_sweep": 16.0, "uplink_power_sweep": 25.4,
        "pilot_length_sweep": 22.0, "ris_element_count_sweep": 25.8,
    }, "table2_status": "Published sweep comparisons; not a numerical target for this experiment"}
    return {
        "action": "nazar-gnn",
        "source": source,
        "result": {
            "model": "Learned two-layer mean-message GNN (synthetic block fading)",
            "ap": bs_name, "ris": ris_name, "users": u, "antennas": m, "ris_elements": n,
            "pilot_slots": L, "pilot_subframes": L // u, "epochs": epochs, "seed": seed,
            "train_scenes": train_n, "test_scenes": test_n,
            "downlink_power_dbm": pd, "uplink_power_dbm": pu, "noise_power_dbm": noise,
            "rician_k": k, "location_noise_m": loc_noise, "position_jitter_m": jitter,
            "with_location_sum_rate_bps_hz": sw, "pilot_only_sum_rate_bps_hz": sn,
            "with_location_min_rate_bps_hz": mw, "pilot_only_min_rate_bps_hz": mn,
            "location_gain_percent": gain,
            "paired_mean_sum_rate_difference_bps_hz": float(paired.mean()),
            "paired_std_sum_rate_difference_bps_hz": float(paired.std(ddof=1)),
            "location_wins": int((paired > 0).sum()),
            "max_power_excess": max(item["stats"]["max_power_excess"] for item in fits),
            "max_unit_modulus_error": max(item["stats"]["max_unit_modulus_error"] for item in fits),
            "max_precoder_permutation_error": max(item["stats"]["precoder_permutation_error"] for item in fits),
            "max_ris_permutation_error": max(item["stats"]["ris_permutation_error"] for item in fits),
            "constraint_check_pass": all(item["stats"]["max_power_excess"] <= 1e-10
                                         and item["stats"]["max_unit_modulus_error"] <= 1e-10 for item in fits),
            "held_out_fingerprints_differ": train_hash != test_hash,
            "train_sha256": train_hash, "test_sha256": test_hash,
        },
        "rows": rows,
        "trace": trace,
        "artifacts": {
            "description": "Training trace x=epoch; y=train sumrate with location; pilot_only=ablation train sumrate",
            "user_order": [node["name"] for node in users],
            "held_out_scene_0": {
                "true_xyz_m": test["positions"][0].tolist(),
                "observed_xyz_m": test["observed_positions"][0].tolist(),
                "with_location": with_loc["artifact"],
                "pilot_only": no_loc["artifact"],
            },
            "held_out_paired_rates": [
                {"scene": i, "with_location_sum_bps_hz": float(a.sum()),
                 "pilot_only_sum_bps_hz": float(b.sum()),
                 "with_location_min_bps_hz": float(a.min()),
                 "pilot_only_min_bps_hz": float(b.min())}
                for i, (a, b) in enumerate(zip(with_loc["rates"], no_loc["rates"]))
            ],
            "train_split_spawn_key": list(train_seed.spawn_key),
            "test_split_spawn_key": list(test_seed.spawn_key),
            "pilot_masks": _complex_parts(masks),
        },
        "warnings": [
            "Synthetic geometry-centered scenes and Gaussian-noise locations, not KITTI point clouds or SFA3D outputs. No original network weights or published sample set.",
            "Location and pilots-only policies share initialization, training scenes, order, architecture and held-out data; features are standardized on training data only.",
            "Source path-loss values converted from dB to amplitude; source noise −100 dB interpreted as −100 dBm. Distance lower bound 1 m and log2 rates are explicit modeling conventions.",
            "Fixed in-distribution held-out geometry around UE nodes; no claim of generalization to new regions or field-measured throughput.",
            "Optimized utility is sum-rate; minimum user rate is evaluated but not guaranteed by this objective. Negative location gain is allowed.",
            "The paper's Table 2 sweep gains are context, not directly comparable to this one setting. No LMMSE/no-RIS baseline or published curve reproduction.",
        ],
    }


def run_nazar_gnn(data):
    return evaluate_nazar_gnn(data)

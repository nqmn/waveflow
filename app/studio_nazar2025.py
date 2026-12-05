"""Nazar, Selim and Qiao (2025) LiDAR–RIS channel-equation audit.

Reference: Sensors 25(1), 75, https://doi.org/10.3390/s25010075.
Replays Eqs. 1–16 and 18–21 using a synthetic, seeded geometry/channel
fixture and a hand-checkable algebra example. Does not train the GNN,
re-run SFA3D on KITTI, or reproduce the article's rate-gain curves.
"""

import math
import cmath

import numpy as np

from app.validators import ValidationError


_DOI = "10.3390/s25010075"
_BS = np.array([100.0, 100.0, 0.0])
_RIS = np.zeros(3)
_USERS = np.array([[3, 4, 0], [6, 8, 0], [10, 2, 1], [8, 12, 2], [12, 5, 1]], dtype=float)
_M, _SIDE, _U = 8, 10, 5
_N = _SIDE ** 2
_SPACING_FACTOR = 1.0  # Paper Eqs. 3/8: 2*pi*d/lambda = 1, not pitch lambda/2.


def _number(settings, name, default, low, high, integer=False):
    raw = settings.get(name, default)
    try:
        if isinstance(raw, bool):
            raise ValueError
        value = float(raw)
        if not math.isfinite(value) or not low <= value <= high:
            raise ValueError
        if integer and not value.is_integer():
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValidationError(f"{name} must be {'an integer' if integer else 'numeric'} in [{low}, {high}]")
    return int(value) if integer else value


def _row(metric, reference, actual, tolerance, unit, basis, formula):
    reference, actual, tolerance = map(float, (reference, actual, tolerance))
    return {
        "metric": metric, "reference": reference, "actual": actual,
        "tolerance": tolerance, "pass": abs(reference - actual) <= tolerance,
        "unit": unit, "basis": basis, "formula": formula,
    }


def _distance(origin, target):
    return float(np.linalg.norm(np.asarray(target) - origin))


def _pathloss(distance, direct=False):
    """Eq. 1/2/7 positive path loss, using metres and log10."""
    offset, slope = (32.6, 36.7) if direct else (30.0, 22.0)
    return offset + slope * math.log10(distance)


def _amplitude(pathloss_db):
    """Convert positive dB path loss into a complex-channel multiplier."""
    return 10.0 ** (-pathloss_db / 20.0)


def _watts(power_dbm):
    return 10.0 ** ((power_dbm - 30) / 10.0)


def _rician_weights(k):
    return math.sqrt(k / (1 + k)), math.sqrt(1 / (1 + k))


def _complex_gaussian(rng, shape):
    """CN(0,I): each real component has variance 1/2."""
    return (rng.standard_normal(shape) + 1j * rng.standard_normal(shape)) / math.sqrt(2)


def _unit(origin, target):
    return (target - origin) / _distance(origin, target)


def _steering_ris(direction):
    """Eq. 3, y-z panel, first index advances along y.

    Interpret the paper's ambiguous i2(n) typography as floor((n-1)/10);
    together with i1(n)=mod(n-1,10) this is a 10×10 grid.
    """
    idx = np.arange(_N)
    return np.exp(1j * _SPACING_FACTOR * ((idx % _SIDE) * direction[1]
                                         + (idx // _SIDE) * direction[2]))


def _steering_bs(direction):
    """Eq. 8, x-axis ULA."""
    return np.exp(1j * _SPACING_FACTOR * np.arange(_M) * direction[0])


def _effective(direct, g, reflected, phi):
    """Eq. 13: H[u,:]=h_d,u+G diag(h_r,u) phi; no conjugation."""
    return direct + (g @ (reflected * phi[None, :]).T).T


def _stream_powers(h, beamformers, noise_w):
    """Eq. 13 with user-u channel for all streams j; no Hermitian transpose."""
    power = np.abs(h @ beamformers) ** 2
    signal = np.diag(power)
    mask = ~np.eye(len(signal), dtype=bool)
    interference = np.sum(np.where(mask, power, 0), axis=1)
    return signal, interference, signal / (interference + noise_w)


def _mrt(h, power_w):
    """Illustrative equal-power MRT (not GNN or optimized MU beamforming)."""
    return (h.conj() / np.linalg.norm(h, axis=1)[:, None]).T * math.sqrt(power_w / h.shape[0])


def _tiny_fixture():
    """Hand-auditable complex 2×2 example, independent of fading/paper geometry.

    A deliberately non-symmetric fixture catches Eq. 14's swapped receiver/
    stream indices. Normalized power units here are arbitrary, not dBm.
    """
    direct = np.array([[1, -1j], [1j, 1]])
    g = np.array([[1, 2], [3, 4]], dtype=complex)
    reflected = np.array([[1, 1j], [2, 1]])
    phi = np.array([1, -1j])
    w = np.array([[1, 0], [0, 2]], dtype=complex)
    h = _effective(direct, g, reflected, phi)
    desired, interference, sinr = _stream_powers(h, w, 1)
    h_ref = np.array([[4, 7-1j], [2-1j, 7-4j]])
    rows = [
        _row("Tiny complex cascaded-channel error", 0, np.max(np.abs(h - h_ref)), 1e-12,
             "amplitude", "Hand-computed complex fixture", "h_d + G diag(h_r) phi"),
        _row("Tiny transmit power", 5, np.sum(np.abs(w) ** 2), 1e-12,
             "normalized power", "Hand-computed Eq. 16", "sum_j ||w_j||^2"),
    ]
    for i, (s, interfer, gamma) in enumerate([(16, 200, 16/201), (260, 5, 260/6)]):
        rows.extend([
            _row(f"Tiny receiver {i+1} desired power", s, desired[i], 1e-12,
                 "normalized power", "Hand-computed Eq. 13", "|H_u^T w_u|^2"),
            _row(f"Tiny receiver {i+1} interference power", interfer, interference[i], 1e-12,
                 "normalized power", "Hand-computed Eq. 13", "sum_j!=u |H_u^T w_j|^2"),
            _row(f"Tiny receiver {i+1} SINR", gamma, sinr[i], 1e-12,
                 "ratio", "Hand-computed Eq. 13 and corrected Eq. 14", "signal/(interference+noise)"),
        ])
    rate = float(np.sum(np.log2(1 + sinr)))
    rows.append(_row("Tiny sum rate", math.log2(1 + 16/201) + math.log2(1 + 260/6),
                     rate, 1e-12, "bit/s/Hz", "Independent arithmetic", "sum_u log2(1+SINR_u)"))
    return sinr, rate, rows


def _pilots(direct, g, reflected, subframes, uplink_w, noise_w, rng):
    """Eq. 18–21, scaled orthogonal DFT pilots and one RIS map per subframe."""
    l0 = direct.shape[0]
    # Rows are x_u^H, per Eq. 18, with actual transmitted power P_ul per slot.
    dft = np.exp(-2j * np.pi * np.outer(np.arange(l0), np.arange(l0)) / l0)
    pilot = math.sqrt(uplink_w) * dft
    gram = pilot @ pilot.conj().T / (l0 * uplink_w)
    orth_error = float(np.max(np.abs(gram - np.eye(l0))))
    exact_frames, noisy_frames, combined, observed = [], [], [], []
    for _ in range(subframes):
        phi = np.exp(1j * rng.uniform(0, 2 * np.pi, _N))
        effective = _effective(direct, g, reflected, phi)
        y = effective.T @ pilot
        noise = math.sqrt(noise_w) * _complex_gaussian(rng, y.shape)
        y_noisy = y + noise
        recovered = y @ pilot.conj().T / (l0 * uplink_w)
        noisy_recovered = y_noisy @ pilot.conj().T / (l0 * uplink_w)
        exact_frames.append(recovered)
        noisy_frames.append(noisy_recovered)
        combined.append(effective.T)
        observed.append(y_noisy)
    reconstruction = float(np.max(np.abs(np.array(exact_frames) - combined)))
    noisy_rmse = float(np.sqrt(np.mean(np.abs(np.array(noisy_frames) - combined) ** 2)))
    return orth_error, reconstruction, noisy_rmse, np.concatenate(observed, axis=1)


def evaluate_nazar_channel(data, geometry=None):
    """Evaluate the fixed-dimension channel model on explicit geometry.

    Legacy replay uses the published/synthetic fixture. The component
    consumes wired endpoint coordinates; paper audit expectations stay fixed.
    """
    if geometry is None:
        bs, ris, users = _BS, _RIS, _USERS
    else:
        try:
            bs, ris, users = (np.asarray(value, dtype=float) for value in geometry)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Invalid multiuser channel geometry") from exc
        if (bs.shape != (3,) or ris.shape != (3,) or users.shape != (_U, 3)
                or not all(np.isfinite(a).all() for a in (bs, ris, users))):
            raise ValidationError("Channel audit requires a BS, RIS and five 3D user locations")
        if min(_distance(bs, ris), *(_distance(bs, u) for u in users),
               *(_distance(ris, u) for u in users)) <= 1e-9:
            raise ValidationError("Channel audit endpoints must have distinct positions")
    if not isinstance(data, dict):
        raise ValidationError("Project must be an object")
    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise ValidationError("Settings must be an object")
    seed = _number(settings, "nazarSeed", 42, 0, 2**32 - 1, integer=True)
    k = _number(settings, "nazarRicianK", 10, 0, 10000)
    downlink_dbm = _number(settings, "nazarDownlinkDbm", 20, -40, 60)
    uplink_dbm = _number(settings, "nazarUplinkDbm", 5, -40, 60)
    noise_dbm = _number(settings, "nazarNoiseDbm", -100, -160, -20)
    length = _number(settings, "nazarPilotLength", 15, 5, 100, integer=True)
    if length % _U:
        raise ValidationError("nazarPilotLength must be a multiple of five (Eq. 18: L=τU)")
    subframes = length // _U
    pd, pu, noise_w = map(_watts, (downlink_dbm, uplink_dbm, noise_dbm))
    channel_rng = np.random.default_rng(np.random.SeedSequence([seed, 0]))
    pilot_rng = np.random.default_rng(np.random.SeedSequence([seed, 1]))
    d_br = _distance(bs, ris)
    d_bu = np.array([_distance(bs, u) for u in users])
    d_ru = np.array([_distance(ris, u) for u in users])
    l_br = _pathloss(d_br)
    l_bu = np.array([_pathloss(d, direct=True) for d in d_bu])
    l_ru = np.array([_pathloss(d) for d in d_ru])
    a_br, a_bu, a_ru = _amplitude(l_br), _amplitude(l_bu), _amplitude(l_ru)
    los_weight, nlos_weight = _rician_weights(k)
    bs_dir = _unit(bs, ris)
    ris_bs_dir = _unit(ris, bs)
    ris_users_dir = np.array([_unit(ris, u) for u in users])
    a_bs, a_ris_bs = _steering_bs(bs_dir), _steering_ris(ris_bs_dir)
    a_ris_users = np.array([_steering_ris(direction) for direction in ris_users_dir])
    g_los = np.outer(a_bs, a_ris_bs.conj())
    direct = a_bu[:, None] * _complex_gaussian(channel_rng, (_U, _M))
    reflected = a_ru[:, None] * (
        los_weight * a_ris_users + nlos_weight * _complex_gaussian(channel_rng, (_U, _N))
    )
    g = a_br * (los_weight * g_los + nlos_weight * _complex_gaussian(channel_rng, (_M, _N)))
    # Single fixed RIS map designed from target UE1 LoS only; no claim of optimality.
    phi = a_ris_bs * a_ris_users[0].conj()
    h = _effective(direct, g, reflected, phi)
    w = _mrt(h, pd)
    desired, interference, sinr = _stream_powers(h, w, noise_w)
    rates = np.log2(1 + sinr)
    power = float(np.sum(np.abs(w) ** 2))

    # Fixed independent geometry data and hand-calculated formulas.
    rows = [
        _row("BS-RIS distance", math.sqrt(20000), d_br, 1e-10, "m",
             "Table 1 coordinates", "sqrt(100^2+100^2)"),
        _row("BS-RIS path loss", 77.3113299523038, l_br, 1e-9, "dB",
             "Eq. 7 and Table 1 coordinates", "30+22log10(sqrt(20000))"),
        _row("UE1-BS distance", math.sqrt(18625), d_bu[0], 1e-10, "m",
             "Synthetic fixture UE1=(3,4,0)", "sqrt(97^2+96^2)"),
        _row("UE1-BS path loss", 110.95626676406306, l_bu[0], 1e-9, "dB",
             "Eq. 1 with synthetic fixture", "32.6+36.7log10(sqrt(18625))"),
        _row("UE1-RIS distance", 5, d_ru[0], 1e-10, "m",
             "Synthetic fixture UE1=(3,4,0)", "sqrt(3^2+4^2)"),
        _row("UE1-RIS path loss", 45.37734009539241, l_ru[0], 1e-9, "dB",
             "Eq. 2 with synthetic fixture", "30+22log10(5)"),
        _row("BS-RIS path loss conversion", 10**(-77.3113299523038/10), a_br*a_br, 1e-19, "ratio",
             "Independent dB power ratio", "(10^(-PL/20))^2"),
        _row("UE1-BS path loss conversion", 10**(-110.95626676406306/10), a_bu[0]**2, 1e-21, "ratio",
             "Independent dB power ratio", "(10^(-PL/20))^2"),
        _row("UE1-RIS path loss conversion", 10**(-45.37734009539241/10), a_ru[0]**2, 1e-16, "ratio",
             "Independent dB power ratio", "(10^(-PL/20))^2"),
        _row("Rician LoS power fraction", k/(1+k), los_weight**2, 1e-12, "ratio",
             "Eq. 2/7", "K/(1+K)"),
        _row("Rician NLoS power fraction", 1/(1+k), nlos_weight**2, 1e-12, "ratio",
             "Eq. 2/7", "1/(1+K)"),
        _row("Rician total expected power", 1, los_weight**2 + nlos_weight**2, 1e-12, "ratio",
             "Independent unit-power normalization", "K/(1+K)+1/(1+K)"),
        _row("RIS UE1 adjacent y phase", 0.8, np.angle(a_ris_users[0,1]), 1e-12, "radians",
             "Eq. 3/5, synthetic UE1", "4/5"),
        _row("RIS UE1 adjacent z phase", 0, np.angle(a_ris_users[0,10]), 1e-12, "radians",
             "Eq. 3/6, synthetic UE1", "0/5"),
        _row("BS adjacent phase", -1/math.sqrt(2), np.angle(a_bs[1]), 1e-12, "radians",
             "Eq. 8/10 and Table 1", "-100/sqrt(20000)"),
        _row("RIS toward BS adjacent y phase", 1/math.sqrt(2), np.angle(a_ris_bs[1]), 1e-12, "radians",
             "Eq. 3/11 and Table 1", "100/sqrt(20000)"),
        _row("RIS toward BS adjacent z phase", 0, np.angle(a_ris_bs[10]), 1e-12, "radians",
             "Eq. 3/12 and Table 1", "0/sqrt(20000)"),
    ]
    # Independent 3D trigonometric formula and explicit scalar element indexing.
    direction_error = 0.0
    for i, u in enumerate(users):
        relative = u - ris
        az = math.atan2(relative[1], relative[0])
        el = math.atan2(relative[2], math.hypot(relative[0], relative[1]))
        explicit = [cmath.exp(1j * (iy * math.sin(az) * math.cos(el) + iz * math.sin(el)))
                    for iz in range(_SIDE) for iy in range(_SIDE)]
        direction_error = max(direction_error, float(np.max(np.abs(a_ris_users[i] - explicit))))
    rows.append(_row("Full 3D steering formula error", 0, direction_error, 1e-11, "amplitude",
                     "Independent spherical-angle Eq. 3", "exp(j*(iy*sin(az)*cos(el)+iz*sin(el)))"))
    rows.append(_row("LoS G rank", 1, np.linalg.matrix_rank(g_los), 0, "rank",
                     "Eq. 9 outer product", "rank(a_BS a_RIS^H)"))
    rows.append(_row("UE1 ideal LoS coherent sum", _N,
                     abs(np.sum(a_ris_bs.conj() * a_ris_users[0] * phi)), 1e-10,
                     "amplitude", "Independent unit-phase alignment", "N aligned unit phasors"))
    rows.append(_row("RIS unit-modulus violation", 0, np.max(np.abs(np.abs(phi)-1)), 1e-12,
                     "amplitude", "Eq. 16", "max abs(|phi|-1)"))
    rows.append(_row("Transmit power constraint", pd, power, max(1e-16,pd*1e-12),
                     "W", "Eq. 16 equal-power MRT baseline", "sum_j ||w_j||^2"))
    explicit_h = np.array([direct[u] + (g @ np.diag(reflected[u])) @ phi for u in range(_U)])
    rows.append(_row("Cascaded signal formulation parity", 0, np.max(np.abs(explicit_h-h)), 1e-12,
                     "amplitude", "Eq. 13 explicit diagonal matrix", "h_d+G diag(h_r) phi"))
    tiny_sinr, tiny_sum_rate, tiny_rows = _tiny_fixture()
    rows.extend(tiny_rows)
    pilot_orthogonality, pilot_reconstruction, pilot_noisy_rmse, pilot_observation = _pilots(
        direct, g, reflected, subframes, pu, noise_w, pilot_rng,
    )
    rows.extend([
        _row("Orthogonal pilot Gram error", 0, pilot_orthogonality, 1e-12,
             "ratio", "Eq. 18 orthogonal DFT fixture", "max abs(XX^H/(L0*P_UL)-I)"),
        _row("Noiseless pilot reconstruction error", 0, pilot_reconstruction, 1e-12,
             "amplitude", "Eq. 19 with explicit pilot-power normalization", "max abs(YX^H/(L0*P_UL)-H^T)"),
    ])
    trace = []
    for dbm in np.linspace(0, 20, 9):
        _, _, sweep_sinr = _stream_powers(h, _mrt(h, _watts(float(dbm))), noise_w)
        trace.append({"x": float(dbm), "downlink_dbm": float(dbm),
                      "y": float(np.sum(np.log2(1 + sweep_sinr))),
                      "sum_rate_bps_hz": float(np.sum(np.log2(1+sweep_sinr)))})
    monotonic_violation = max(0.0, -float(np.min(np.diff([r["y"] for r in trace]))))
    rows.append(_row("Fixed-channel rate sweep monotonic violation", 0, monotonic_violation, 1e-10,
                     "bit/s/Hz", "Same channel, same relative MRT power across sweep",
                     "max(0,-min(diff(sumrate)))"))
    user_rows = [
        {
            "user": i+1, "x_m": float(u[0]), "y_m": float(u[1]), "z_m": float(u[2]),
            "distance_bs_m": float(d_bu[i]), "distance_ris_m": float(d_ru[i]),
            "direct_loss_db": float(l_bu[i]), "ris_user_loss_db": float(l_ru[i]),
            "desired_w": float(desired[i]), "interference_w": float(interference[i]),
            "sinr_db": float(10*math.log10(sinr[i])), "rate_bps_hz": float(rates[i]),
        }
        for i, u in enumerate(users)
    ]
    result = {
        "source_doi": _DOI, "source_url": f"https://doi.org/{_DOI}",
        "model": "Nazar 2025 channel equations and seeded MRT illustration",
        "bs_antennas": _M, "ris_elements": _N, "user_count": _U,
        "pilot_length": length, "pilot_subframes": subframes, "spacing_factor": _SPACING_FACTOR,
        "spacing_wavelengths": _SPACING_FACTOR/(2*math.pi),
        "bs_ris_distance_m": d_br, "bs_ris_pathloss_db": l_br,
        "ue1_bs_distance_m": float(d_bu[0]), "ue1_bs_pathloss_db": float(l_bu[0]),
        "ue1_ris_distance_m": float(d_ru[0]), "ue1_ris_pathloss_db": float(l_ru[0]),
        "rician_k_linear": k,
        "rician_los_power_fraction": los_weight**2,
        "rician_nlos_power_fraction": nlos_weight**2,
        "tiny_sinr_u1": float(tiny_sinr[0]), "tiny_sinr_u2": float(tiny_sinr[1]),
        "tiny_sum_rate_bps_hz": tiny_sum_rate,
        "pilot_orthogonality_error": pilot_orthogonality,
        "pilot_reconstruction_error": pilot_reconstruction,
        "noisy_pilot_rmse": pilot_noisy_rmse,
        "downlink_dbm": downlink_dbm, "uplink_dbm": uplink_dbm,
        "noise_dbm": noise_dbm, "noise_w": noise_w,
        "transmit_power_w": power,
        "illustrative_sum_rate_bps_hz": float(np.sum(rates)),
        "seed": seed,
        "checks_passed": sum(r["pass"] for r in rows),
        "checks_total": len(rows),
        "all_checks_pass": all(r["pass"] for r in rows),
    }
    return {
        "action": "nazar-channel",
        "result": result, "rows": rows, "trace": trace, "user_rows": user_rows,
        "artifacts": {
            "bs_position_m": bs.tolist(), "ris_position_m": ris.tolist(),
            "synthetic_ue_positions_m": users.tolist(),
            "channel_shapes": {"direct": [_U, _M], "ris_user": [_U, _N],
                               "ris_bs": [_M, _N], "effective": [_U, _M]},
            "continuous_ris_phase_grid_deg": (np.degrees(np.angle(phi)) % 360).reshape(_SIDE, _SIDE).tolist(),
            "uplink_received_pilot_real": pilot_observation.real.tolist(),
            "uplink_received_pilot_imag": pilot_observation.imag.tolist(),
        },
        "warnings": [
            "The article supplies the BS/RIS positions and array sizes, but not its original KITTI/SFA3D user coordinates. " +
            ("The five users here are synthetic, fixed fixtures; graph coordinates do not select or modify this reference."
             if geometry is None else
             "The five editable user positions are wired graph geometry; original paper/fixture audit targets remain fixed."),
            "Eqs. 1/2/7 give positive path loss in dB. Channel amplitudes use 10^(-PL/20), not the dB number itself. "
            "The paper's Table 1 noise is written as -100 dB; this fixture explicitly interprets it as -100 dBm "
            "to use watts consistently with transmit-power settings. K is linear.",
            "The RIS and BS spacing factor is 2πd/λ=1 (not half-wavelength). "
            "The RIS grid second index is interpreted as floor((n-1)/10) for a 10×10 y-z panel.",
            "Eq. 14 prints inconsistent channel indices A_i and h_k. Eq. 13 implies the same user-u effective channel "
            "for desired and interfering streams. The two-user complex fixture checks this convention. "
            "Rates use log2 for bit/s/Hz; the printed log base is unspecified.",
            "Pilot orthogonality checks implement the Eq. 18 subframes with L=τU; L must be a positive multiple of five. "
            "The paper also sweeps shorter/nonmultiple pilot lengths; those cases are not reproduced here. "
            "Nonunit pilot power is explicitly normalized when decorrelating.",
            "The fixed RIS map focuses in ideal LoS toward UE1; equal-power MRT with known CSI is illustrative only. "
            "No original KITTI data, SFA3D detector, GNN training, LMMSE benchmark or paper's reported gains are reproduced. "
            "The rate trace is this seeded block's fixed-channel power sweep, not Fig. 6.",
        ],
        "source": {
            "title": "Revolutionizing RIS Networks: LiDAR-Based Data-Driven Approach to Enhance RIS Beamforming",
            "authors": "Ahmad M. Nazar, Mohamed Y. Selim, Daji Qiao",
            "journal": "Sensors", "year": 2025, "volume": 25, "issue": 1, "article_number": 75,
            "doi": _DOI, "publisher_url": "https://www.mdpi.com/1424-8220/25/1/75",
            "reference": "Section 3.2 Eqs. 1–16 and 18–21; Table 1. Synthetic geometry and numerical audit, not GNN curves",
        },
    }


def run_nazar_channel(data):
    """Legacy fixed-geometry reference replay."""
    return evaluate_nazar_channel(data)

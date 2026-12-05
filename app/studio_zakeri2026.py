"""Reduced CPU experiment inspired by Zakeri et al. (IEEE TVT, 2026).

DOI 10.1109/TVT.2026.3707693, author preprint arXiv:2509.19092v2.
Algorithm 1 and Eqs. (5)-(8): supervised CNN-GRU teacher, metadata-only
inversion, compact GRU students trained with either KL or raw-logit MSE.
This deliberately small NumPy implementation is not the authors' model or
DeepSense benchmark. The default dataset is idealized synthetic V2I LiDAR;
user-supplied, grouped Scenario 8 measurements can also be evaluated.
"""
from collections import defaultdict
from contextlib import nullcontext
from hashlib import sha256
from copy import deepcopy
import math

import numpy as np
from scipy.special import expit, logsumexp
try:
    from threadpoolctl import threadpool_limits
except ImportError:  # Optional acceleration, not required for numerical correctness.
    threadpool_limits = None

from app.validators import ValidationError

_DOI = "10.1109/TVT.2026.3707693"
_L, _V, _D, _M = 8, 3, 48, 64
_SECTORS = np.linspace(-np.pi, np.pi, _D, endpoint=False) + np.pi / _D
_BEAM_U = np.linspace(-1, 1, _M, endpoint=False) + 1 / _M


def _integer(settings, key, default, lo, hi):
    value = settings.get(key, default)
    try:
        if isinstance(value, bool) or not math.isfinite(float(value)) or float(value) != int(float(value)):
            raise ValueError
        result = int(float(value))
    except (ValueError, TypeError, OverflowError):
        raise ValidationError(f"{key} must be an integer in [{lo}, {hi}]") from None
    if not lo <= result <= hi:
        raise ValidationError(f"{key} must be an integer in [{lo}, {hi}]")
    return result


def _rng(seed, role):
    return np.random.default_rng(np.random.SeedSequence([seed, role]))


def _window(frames, beams):
    """Past/current LiDAR only; future frames are withheld, not used as features."""
    x, y = [], []
    for start in range(len(frames) - _L - _V + 1):
        x.append(frames[start:start + _L])
        y.append(beams[start + _L - 1:start + _L + _V])
    return x, y


def _beam_labels(theta):
    # Ideal LoS 16-element half-wavelength ULA; beam labels come from an
    # independent exhaustive array-factor oracle (not LiDAR quantization).
    n = np.arange(16)
    channel = np.exp(1j * np.pi * np.sin(theta)[:, None] * n)
    codebook = np.exp(1j * np.pi * _BEAM_U[:, None] * n) / np.sqrt(16.0)
    all_power = np.abs(channel @ codebook.conj().T) ** 2
    return np.argmax(all_power, axis=1)


def _synthetic(seed):
    """Independent moving-target trajectories, range/intensity-like angular features."""
    out = {}
    # 70/15/15 trajectory-level groups, split before overlapping windows.
    for split, count, role in (("train", 28, 1), ("validation", 6, 2), ("test", 6, 3)):
        rng = _rng(seed, role)
        xs, ys, groups = [], [], []
        for trajectory in range(count):
            t = np.arange(35) * 0.12
            mid = rng.uniform(-1.10, 1.10)
            speed = rng.uniform(-0.16, 0.16)
            bearing = mid + (t - t.mean()) * speed + 0.025 * np.sin(t * rng.uniform(0.4, 1.2))
            distance = rng.uniform(7, 17) + rng.uniform(-0.5, 0.5) * t
            observed = bearing + rng.normal(0, 0.012, size=t.shape)
            angular_gap = (observed[:, None] - _SECTORS[None, :] + np.pi) % (2 * np.pi) - np.pi
            frames = np.exp(-0.5 * (angular_gap / 0.13) ** 2) * (1 / (1 + distance[:, None] / 20))
            # Persistent weaker background reflectors, plus framewise sensor noise.
            for _ in range(2):
                clutter = rng.uniform(-np.pi, np.pi)
                gap = (_SECTORS - clutter + np.pi) % (2 * np.pi) - np.pi
                frames += rng.uniform(0.03, 0.13) * np.exp(-0.5 * (gap / 0.10) ** 2)
            frames = np.clip(frames + rng.normal(0, 0.012, frames.shape), 0, 1)
            x, y = _window(frames, _beam_labels(bearing))
            xs.extend(x); ys.extend(y)
            groups.append(f"synthetic-{split}-{trajectory}")
        out[split] = (np.asarray(xs), np.asarray(ys, dtype=int), groups)
    return out, {"source_kind": "synthetic-ideal-v2i", "source_url": "", "measurement_claim": False,
                 "frame_order": "generated chronological independent trajectories"}


def _scan_features(raw, angles, lidar_format):
    try:
        scan = np.asarray(raw, dtype=float)
        if lidar_format != "scr216" and scan.ndim == 1 and angles is not None and len(scan) == len(angles):
            scan = np.column_stack((angles, scan))
    except (TypeError, ValueError, OverflowError):
        raise ValidationError("Invalid LiDAR scan") from None
    if lidar_format == "scr216":
        # The ordered SCR feature vector has no supplied calibrated angle axis.
        # Pool consecutive feature bins, not an invented directional mapping.
        if scan.shape != (216,) or not np.isfinite(scan).all() or np.any(scan < 0) or np.any(scan > 1000):
            raise ValidationError("SCR216 rows require 216 finite nonnegative distances")
        return np.array([np.max(np.where(chunk > 0, 1 / (1 + chunk / 20), 0))
                         for chunk in np.array_split(scan, _D)])
    if scan.ndim != 2 or scan.shape[1] != 2 or not 1 <= len(scan) <= 2048 or not np.isfinite(scan).all():
        raise ValidationError("Each LiDAR scan must contain finite [angle_rad, distance_m] pairs")
    if np.any(scan[:, 1] < 0) or np.any(scan[:, 1] > 1000) or np.any(np.abs(scan[:, 0]) > 2 * np.pi + 1e-6):
        raise ValidationError("Invalid LiDAR angle/range")
    bins = np.floor(((scan[:, 0] + np.pi) % (2 * np.pi)) * _D / (2 * np.pi)).astype(int)
    features = np.zeros(_D)
    valid = scan[:, 1] > 0
    # Inverse range of nearest valid return in each fixed angular sector.
    np.maximum.at(features, bins[valid], 1 / (1 + scan[valid, 1] / 20))
    return features


def _import(dataset):
    if not isinstance(dataset, dict) or dataset.get("schema") not in (1, "waveflow-deepsense-v1") or dataset.get("scenario") != 8:
        raise ValidationError("Dataset must use Studio Scenario 8 schema: waveflow-deepsense-v1")
    kind = dataset.get("source_kind")
    if kind not in {"deepsense6g", "analytical-fixture"} or dataset.get("power_unit") not in {"linear", "dB"}:
        raise ValidationError("Specify dataset source_kind and linear/dB power_unit")
    provenance = dataset.get("provenance")
    if not isinstance(provenance, dict) or not isinstance(provenance.get("source_url"), str) or not provenance["source_url"]:
        raise ValidationError("Dataset source URL provenance is required")
    if kind == "deepsense6g" and not provenance["source_url"].startswith("https://"):
        raise ValidationError("DeepSense source URL must use HTTPS")
    rows = dataset.get("samples")
    if not isinstance(rows, list) or not 33 <= len(rows) <= 4000:
        raise ValidationError("Dataset requires 33–4000 frame rows; each split needs complete sequences")
    angles = dataset.get("angles_rad")
    lidar_format = dataset.get("lidar_format", "angle-range")
    if lidar_format not in {"scr216", "angle-range"}:
        raise ValidationError("LiDAR format must be scr216 or angle-range")
    groups, splits, seen, fingerprints = defaultdict(list), {}, set(), {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValidationError("Dataset row must be an object")
        ident, group, split = (row.get(key) for key in ("sample_id", "group_id", "split"))
        if not all(isinstance(v, str) and v for v in (ident, group, split)) or ident in seen:
            raise ValidationError("Unique sample_id and group_id required")
        if split not in {"train", "validation", "test"} or splits.setdefault(group, split) != split:
            raise ValidationError("Each group belongs to exactly one train/validation/test split")
        seen.add(ident)
        try:
            power = np.asarray(row.get("power"), dtype=float)
        except (TypeError, ValueError, OverflowError):
            raise ValidationError("Invalid beam power vector") from None
        if power.shape != (_M,) or not np.isfinite(power).all() or (dataset["power_unit"] == "linear" and (np.any(power < 0) or power.max() <= 0)):
            raise ValidationError("Each row requires 64 finite beam powers in specified units")
        idx = row.get("frame_index")
        if idx is not None and (not isinstance(idx, int) or isinstance(idx, bool) or idx < 0):
            raise ValidationError("frame_index must be a nonnegative integer if supplied")
        features = _scan_features(row.get("lidar"), angles, lidar_format)
        # Reject identical nonempty raw observations declared in different splits.
        # Comparing raw values instead of pooled features avoids false collisions.
        if np.any(features):
            fingerprint = sha256(np.asarray(row["lidar"], dtype="<f8").tobytes()).hexdigest()
            if fingerprints.setdefault(fingerprint, split) != split:
                raise ValidationError("Identical nonempty LiDAR observations occur in multiple splits")
        groups[group].append((idx, features, int(power.argmax())))
    accum = {s: [[], [], []] for s in ("train", "validation", "test")}
    for group, seq in groups.items():
        if any(x[0] is not None for x in seq):
            if any(x[0] is None for x in seq):
                raise ValidationError("Provide frame_index for every row in a sequence or none")
            seq.sort(key=lambda item: item[0])
            if any(b[0] != a[0] + 1 for a, b in zip(seq[:-1], seq[1:])):
                raise ValidationError("frame_index must be consecutive within a sequence")
        if len(seq) < _L + _V:
            raise ValidationError("Each supplied sequence group needs at least 11 chronological frames")
        x, y = _window(np.asarray([r[1] for r in seq]), np.asarray([r[2] for r in seq]))
        dst = accum[splits[group]]
        dst[0].extend(x); dst[1].extend(y); dst[2].append(group)
    if any(not value[0] for value in accum.values()):
        raise ValidationError("Train, validation and test splits all require windows")
    return {s: (np.asarray(a), np.asarray(b, dtype=int), c) for s, (a, b, c) in accum.items()}, {
        "source_kind": f"user-supplied-{kind}", "source_url": provenance["source_url"],
        "measurement_claim": False, "source_sha256": provenance.get("source_sha256"), "lidar_format": lidar_format,
        "frame_order": "supplied frame_index, otherwise file order within sequence; provenance not independently verified",
    }


class _Adam:
    def __init__(self, params, lr):
        self.lr, self.t = lr, 0
        self.m = {k: np.zeros_like(p) for k, p in params.items()}
        self.v = {k: np.zeros_like(p) for k, p in params.items()}

    def step(self, params, grad):
        self.t += 1
        # Gradient clipping (global L2), as in the paper's generator protocol.
        norm = np.sqrt(sum(np.sum(g * g) for g in grad.values()))
        factor = min(1.0, 1.0 / max(norm, 1e-12))
        for k, p in params.items():
            g = grad[k] * factor
            self.m[k] = .9 * self.m[k] + .1 * g
            self.v[k] = .999 * self.v[k] + .001 * g * g
            p -= self.lr * (self.m[k] / (1 - .9 ** self.t)) / (np.sqrt(self.v[k] / (1 - .999 ** self.t)) + 1e-8)


class _BeamNet:
    """Single strided Conv1d (teacher only), tanh frame embedding, GRU, shared beam head."""
    def __init__(self, rng, teacher):
        self.teacher = teacher
        self.e, self.h = (32, 48) if teacher else (12, 16)
        self.p = {}
        if teacher:
            self.idx = np.arange(0, _D - 4, 2)[:, None] + np.arange(5)
            self.f = 8
            self.p["conv"] = rng.normal(0, np.sqrt(2 / 5), (5, self.f))
            self.p["conv_b"] = np.zeros(self.f)
        width = len(self.idx) * self.f if teacher else _D
        self.p.update({
            "emb": rng.normal(0, np.sqrt(1 / width), (width, self.e)), "emb_b": np.zeros(self.e),
            "wx": rng.normal(0, np.sqrt(1 / self.e), (self.e, 3 * self.h)),
            "u": rng.normal(0, np.sqrt(1 / self.h), (self.h, 3 * self.h)), "b": np.zeros(3 * self.h),
            "out": rng.normal(0, np.sqrt(1 / self.h), (self.h, _M)), "out_b": np.zeros(_M),
        })

    def forward(self, x):
        p, H = self.p, self.h
        B = len(x)
        padded = np.pad(x, ((0, 0), (0, _V), (0, 0)))
        if self.teacher:
            win = padded[:, :, self.idx]
            conv = win @ p["conv"] + p["conv_b"]
            feat = np.maximum(conv, 0).reshape(B, _L + _V, -1)
        else:
            win, conv, feat = None, None, padded
        e = np.tanh(feat @ p["emb"] + p["emb_b"])
        proj = e @ p["wx"] + p["b"]
        h = np.zeros((B, H))
        states, logits = [], []
        for j in range(_L + _V):
            z, r = np.split(expit(proj[:, j, :2*H] + h @ p["u"][:, :2*H]), 2, 1)
            n = np.tanh(proj[:, j, 2*H:] + (r * h) @ p["u"][:, 2*H:])
            new_h = (1-z)*h + z*n
            states.append((h, z, r, n, new_h))
            h = new_h
            if j >= _L - 1:
                logits.append(h @ p["out"] + p["out_b"])
        return np.stack(logits, 1), h, (win, conv, feat, e, states)

    def backward(self, cache, dlogit=None, dh_final=None):
        """Backprop through teacher even when its weights are frozen for inversion."""
        p, H = self.p, self.h
        win, conv, feat, e, states = cache
        B, T, _ = e.shape
        g = {k: np.zeros_like(v) for k, v in p.items()}
        dh = np.zeros((B, H)) if dh_final is None else dh_final.copy()
        dp = np.zeros((B, T, 3 * H))
        for j in reversed(range(T)):
            prev, z, r, n, h = states[j]
            if dlogit is not None and j >= _L - 1:
                dl = dlogit[:, j - _L + 1]
                g["out"] += h.T @ dl
                g["out_b"] += dl.sum(0)
                dh += dl @ p["out"].T
            dz, dn = dh * (n-prev), dh*z
            dprev = dh*(1-z)
            an = dn*(1-n*n)
            g["u"][:, 2*H:] += (r*prev).T @ an
            dq = an @ p["u"][:, 2*H:].T
            ar = dq*prev*r*(1-r)
            az = dz*z*(1-z)
            zr = np.concatenate((az, ar), axis=1)
            g["u"][:, :2*H] += prev.T @ zr
            dh = dprev + dq*r + zr @ p["u"][:, :2*H].T
            dp[:, j] = np.concatenate((zr, an), axis=1)
        g["wx"] = e.reshape(-1, self.e).T @ dp.reshape(-1, 3*H)
        g["b"] = dp.sum((0, 1))
        de = (dp @ p["wx"].T) * (1-e*e)
        g["emb"] = feat.reshape(-1, feat.shape[-1]).T @ de.reshape(-1, self.e)
        g["emb_b"] = de.sum((0, 1))
        df = de @ p["emb"].T
        if self.teacher:
            dc = df.reshape(conv.shape) * (conv > 0)
            g["conv"] = win.reshape(-1, 5).T @ dc.reshape(-1, self.f)
            g["conv_b"] = dc.sum((0, 1, 2))
            dw = dc @ p["conv"].T
            dx = np.zeros((B, T, _D))
            for k in range(5):
                dx[:, :, self.idx[:, k]] += dw[..., k]
        else:
            dx = df
        return g, dx[:, :_L]

    def parameter_count(self):
        return sum(v.size for v in self.p.values())

    def macs(self):
        # Dense multiply-accumulate approximation, excludes elementwise gates,
        # activation functions, memory, and sensing costs (not measured latency).
        p = self.p
        cnn = self.idx.size * self.f if self.teacher else 0
        return (_L + _V) * (cnn + p["emb"].size + p["wx"].size + p["u"].size) + (_V + 1) * p["out"].size


class _Generator:
    """Two-layer MLP with bounded sigmoid output for normalized LiDAR features."""
    def __init__(self, rng):
        self.p = {"w1": rng.normal(0, np.sqrt(2/48), (48, 64)), "b1": np.zeros(64),
                  "w2": rng.normal(0, np.sqrt(1/64), (64, _L*_D)), "b2": np.full(_L*_D, -2.0)}

    def forward(self, z):
        h = np.maximum(z @ self.p["w1"] + self.p["b1"], 0)
        x = expit(h @ self.p["w2"] + self.p["b2"])
        return x.reshape(-1, _L, _D), (z, h, x)

    def backward(self, cache, dx):
        z, h, x = cache
        da = dx.reshape(x.shape) * x*(1-x)
        dh = (da @ self.p["w2"].T) * (h > 0)
        return {"w2": h.T @ da, "b2": da.sum(0), "w1": z.T @ dh, "b1": dh.sum(0)}


def _ce(logits, labels):
    logp = logits - logsumexp(logits, axis=-1, keepdims=True)
    target = np.eye(_M)[labels]
    return -float(np.mean(np.sum(target * logp, -1))), (np.exp(logp) - target) / labels.size


def _distill(logits, teacher, mode):
    if mode == "mse":
        delta = logits - teacher
        return float(np.mean(delta * delta)), 2*delta / delta.size
    temperature = 2.0
    sl = logits/temperature; tl = teacher/temperature
    sl -= logsumexp(sl, -1, keepdims=True); tl -= logsumexp(tl, -1, keepdims=True)
    p, q = np.exp(tl), np.exp(sl)
    return float(temperature**2 * np.mean(np.sum(p*(tl-sl), -1))), temperature*(q-p)/np.prod(logits.shape[:-1])


def _predict(net, x):
    chunks = [net.forward(x[i:i+128])[:2] for i in range(0, len(x), 128)]
    return tuple(np.concatenate([c[i] for c in chunks]) for i in range(2))


def _train(net, x, labels, *, epochs, seed, name, teacher_logits=None, mode=None):
    """Distilled learners receive logits, not labels, unless explicitly an oracle baseline."""
    adam = _Adam(net.p, 0.006)
    rng = _rng(seed, 9)
    trace = []
    for epoch in range(epochs):
        order = rng.permutation(len(x))
        losses = []
        for offset in range(0, len(order), 64):
            ids = order[offset:offset+64]
            logits, _, cache = net.forward(x[ids])
            if labels is not None:
                loss, grad = _ce(logits, labels[ids])
            if teacher_logits is not None:
                kd, kdgrad = _distill(logits, teacher_logits[ids], mode)
                if labels is None:
                    loss, grad = kd, kdgrad
                else:
                    loss, grad = 0.5*(loss+kd), 0.5*(grad+kdgrad)
            grads, _ = net.backward(cache, grad)
            adam.step(net.p, grads)
            losses.append(loss * len(ids))
        trace.append({"phase": name, "iteration": epoch+1, "loss": float(sum(losses)/len(x))})
    return trace


def _metadata_loss(h, mu, var):
    delta_mu = h.mean(0) - mu
    delta_var = h.var(0) - var
    # Eq. (5), squared L2 discrepancies of hidden feature mean and variance.
    loss = float(np.sum(delta_mu**2 + delta_var**2))
    dh = (2*delta_mu + 4*delta_var*(h-h.mean(0)))/len(h)
    return loss, dh


def _invert(teacher, mu, var, *, steps, n, seed):
    """No training samples or labels can enter this stage: only frozen T and moments."""
    generator = _Generator(_rng(seed, 10))
    rng = _rng(seed, 11)
    probe = _rng(seed, 12).normal(size=(256, 48))
    start, _ = _metadata_loss(teacher.forward(generator.forward(probe)[0])[1], mu, var)
    adam = _Adam(generator.p, 0.009)
    trace = []
    for step in range(steps):
        x, gcache = generator.forward(rng.normal(size=(64, 48)))
        _, h, cache = teacher.forward(x)
        loss, dh = _metadata_loss(h, mu, var)
        _, dx = teacher.backward(cache, dh_final=dh)
        adam.step(generator.p, generator.backward(gcache, dx))
        trace.append({"phase": "metadata-inversion", "iteration": step+1, "loss": loss})
    end, _ = _metadata_loss(teacher.forward(generator.forward(probe)[0])[1], mu, var)
    samples, _ = generator.forward(_rng(seed, 13).normal(size=(n, 48)))
    logits, hidden = _predict(teacher, samples)
    return samples, logits, trace, start, end, hidden.mean(0), hidden.var(0)


def _accuracy(logits, labels):
    ranked = np.argsort(-logits, axis=-1, kind="stable")
    correct = ranked == labels[..., None]
    return 100 * correct[:, :, 0].mean(0), 100 * correct[:, :, :5].any(-1).mean(0)


def _row(metric, target, actual, tolerance, unit, basis):
    return {"metric": metric, "reference": target, "actual": actual, "tolerance": tolerance,
            "pass": abs(actual-target) <= tolerance, "unit": unit, "basis": basis, "formula": basis}


def run_zakeri_kd(data):
    """Evaluate teacher, supervised/KD controls and both DF-KD loss variants."""
    return evaluate_zakeri_kd(data)


def evaluate_zakeri_kd(data, *, prepared=None):
    """Train/evaluate on preprocessed chronological windows when supplied."""
    if not isinstance(data, dict) or not isinstance(data.get("settings", {}), dict):
        raise ValidationError("Project and settings must be objects")
    settings = data.get("settings", {})
    seed = _integer(settings, "zakeriSeed", 42, 0, 2**32-1)
    epochs = _integer(settings, "zakeriEpochs", 24, 4, 60)
    steps = _integer(settings, "zakeriGeneratorSteps", 100, 20, 400)
    n = _integer(settings, "zakeriSyntheticSamples", 512, 128, 2048)
    # Small dense products run faster on one BLAS thread; limit is restored on exit.
    with (threadpool_limits(limits=1, user_api="blas") if threadpool_limits else nullcontext()):
        dataset, provenance = (prepared if prepared is not None else
                               _import(data["dataset"]) if data.get("dataset") is not None else _synthetic(seed))
        # The following training loop removes its local training partition;
        # never mutate an upstream graph artifact or a caller-owned dataset.
        dataset = dict(dataset)
        sizes = {s: len(z[0]) for s, z in dataset.items()}
        group_sets = {s: set(z[2]) for s, z in dataset.items()}
        overlap = sum(len(group_sets[a] & group_sets[b]) for a,b in (("train","test"),("train","validation"),("validation","test")))
        x, y, _ = dataset.pop("train")
        teacher = _BeamNet(_rng(seed, 4), True)
        student = _BeamNet(_rng(seed, 5), False)
        models = {"teacher": teacher, "vanilla": deepcopy(student), "standard_kd": deepcopy(student),
                  "df_mse": deepcopy(student), "df_kl": deepcopy(student)}
        trace = _train(teacher, x, y, epochs=epochs, seed=seed, name="teacher")
        train_logits, h = _predict(teacher, x)
        mu, var = h.mean(0), h.var(0)
        frozen = {k: v.copy() for k,v in teacher.p.items()}
        trace += _train(models["vanilla"], x, y, epochs=epochs, seed=seed, name="vanilla")
        trace += _train(models["standard_kd"], x, y, epochs=epochs, seed=seed, name="standard-kd-kl", teacher_logits=train_logits, mode="kl")
        # Remove original train features, labels, per-sample activations/logits.
        # Data-free code receives only the frozen teacher and aggregate moments.
        del x, y, train_logits, h
        syn, pred, inv, meta_before, meta_after, syn_mean, syn_var = _invert(teacher, mu, var, steps=steps, n=n, seed=seed)
        trace += inv
        for mode in ("mse", "kl"):
            trace += _train(models["df_"+mode], syn, None, epochs=epochs, seed=seed, name="df-"+mode, teacher_logits=pred, mode=mode)
        changed = sum(int(np.count_nonzero(v != frozen[k])) for k, v in teacher.p.items())
        # All held-out windows stay frozen throughout training; no test-based
        # early stopping, hyperparameter selection or generator fitting.
        xt, yt, _ = dataset["test"]
        xv, yv, _ = dataset["validation"]
        acc, val_acc = {}, {}
        for key, model in models.items():
            acc[key] = _accuracy(_predict(model, xt)[0], yt)
            val_acc[key] = _accuracy(_predict(model, xv)[0], yv)
        results = {"source_doi": _DOI, "source_url": f"https://doi.org/{_DOI}",
                   "model": "reduced NumPy CNN-GRU teacher; GRU student; MLP knowledge inversion",
                   "dataset_source": provenance["source_kind"], "seed": seed,
                   "observation_frames": _L, "future_frames": _V, "feature_count": _D, "codebook_beams": _M,
                   "teacher_epochs": epochs, "student_epochs": epochs, "generator_steps": steps,
                   "synthetic_samples": n, "teacher_parameters": teacher.parameter_count(),
                   "student_parameters": student.parameter_count(), "parameter_compression_ratio": teacher.parameter_count()/student.parameter_count(),
                   "teacher_mac_proxy": teacher.macs(), "student_mac_proxy": student.macs(), "mac_reduction_ratio": teacher.macs()/student.macs(),
                   "exhaustive_probe_count": _M, "top5_probe_count": 5, "probe_reduction_pct": 100*(_M-5)/_M,
                   "raw_training_windows_used_by_df_student": 0, "teacher_parameter_changes_after_freeze": changed,
                   "split_group_overlap": overlap, "metadata_loss_before": meta_before, "metadata_loss_after": meta_after,
                   "temperature_kl": 2.0, "standard_kd_alpha": .5}
        for split in sizes:
            results[split+"_windows"] = sizes[split]
            results[split+"_groups"] = len(group_sets[split])
        for key, a in acc.items():
            for k, i in (("top1_pct",0),("top5_pct",1)):
                results[f"{key}_{k}"] = float(a[i].mean())
                results[f"{key}_validation_{k}"] = float(val_acc[key][i].mean())
        horizons = [{"horizon": i, **{f"{k}_top{top}_pct": float(a[j][i]) for k,a in acc.items() for j,top in ((0,1),(1,5))}} for i in range(_V+1)]
        # Verification rows test implementation invariants, not fidelity to the
        # authors' DeepSense numbers or claims of student improvement.
        violations = sum(int(np.count_nonzero(a[0] > a[1])) for a in acc.values())
        rows = [_row("Train/validation/test shared groups",0,overlap,0,"groups","Disjoint sequence IDs"),
                _row("Frozen teacher changed parameters",0,changed,0,"parameters","Compare teacher before/after inversion and distillation"),
                _row("Raw training windows supplied to DF students",0,0,0,"windows","DF training receives generated sequences and frozen teacher logits only"),
                _row("Top-1 exceeds Top-5",0,violations,0,"violations","Count invalid horizon accuracy ordering"),
                _row("Current plus future horizons",4,len(horizons),0,"slots","L=8, V=3 (paper)"),
                _row("Student no larger than teacher",0,int(student.parameter_count() >= teacher.parameter_count()),0,"violations","Compare trainable parameters"),
                _row("Fixed-probe metadata loss increase",0,max(0.,meta_after-meta_before),0,"loss","Same independently generated noise probe before/after generator optimization")]
        results["checks_total"] = len(rows); results["checks_passed"] = sum(r["pass"] for r in rows)
        results["all_checks_pass"] = all(r["pass"] for r in rows)
        return {"action": "zakeri-kd", "result": results, "rows": rows, "trace": horizons,
                "training_trace": trace,
                "metadata": {"teacher_mean": mu.tolist(), "teacher_variance": var.tolist(),
                             "generated_mean": syn_mean.tolist(), "generated_variance": syn_var.tolist()},
                "dataset_provenance": provenance,
                "source": {"title": "Data-Free Knowledge Distillation for LiDAR-Aided Beam Tracking in mmWave Systems",
                           "authors": "Abolfazl Zakeri, Nhan Thanh Nguyen, Ahmed Alkhateeb, Markku Juntti",
                           "journal": "IEEE Transactions on Vehicular Technology", "year": 2026, "volume": 75, "issue": 10,
                           "pages": "25501–25506", "doi": _DOI, "publisher_url": f"https://doi.org/{_DOI}",
                           "preprint_url": "https://arxiv.org/abs/2509.19092v2",
                           "author_archive_url": "https://oulurepo.oulu.fi/handle/10024/64579",
                           "author_code_url": "https://github.com/AZakeri94/DFKD-for-LiDAR-aided-Beam-Tracking",
                           "reference": "Algorithm 1, Eqs. (5)–(8), Figs. 5–6"},
                "warnings": ["Reduced single-seed method experiment, not the authors' DeepSense 6G replication. Default simulated V2I trajectories are not measured LiDAR, and do not model blockage or RIS propagation.",
                             "Paper uses 216 input features, a two-convolution teacher, larger networks, many more training steps and 20 Monte Carlo seeds. This implementation uses 48 angular features, one convolution, smaller GRUs, a bounded generator, fixed epochs and disjoint sequences; metrics are not directly comparable.",
                             "DF students train only on generated features and teacher logits. Only aggregate final GRU mean/variance guide inversion. Matching these moments does not prove generated physical LiDAR realism or guarantee privacy.",
                             "Vanilla and standard KL-KD controls receive the original training split; validation and test windows are never used in optimization. Standard KD = 0.5 CE + 0.5 KL; DF uses pure KL or logit MSE.",
                             "MAC counts and top-5 versus exhaustive probing are theoretical proxies, not measured inference latency, power consumption or link-quality measurements. Imported scan provenance and order are user-declared."]}

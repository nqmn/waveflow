"""Synthetic complex-CSI forecasting fixture for the generic Studio predictor.

This is a reproducible temporal data generator, not a propagation simulator,
measured CSI dataset, or reproduction of a published CNN+AR model.
"""
import math

import numpy as np

from app.studio_predictor import DATASET_SCHEMA, MAX_ROWS, _number
from app.validators import ValidationError

GROUP = "trajectory_id"
TARGETS = ["csi_future_re", "csi_future_im"]
PERSISTENCE = ["csi_re_lag0", "csi_im_lag0"]
SOURCE = "synthetic-csi-forecast"


def generate_csi_dataset(data, settings):
    params = data.get("csi", {})
    if not isinstance(params, dict):
        raise ValidationError("CSI options must be an object")
    allowed = {"trajectories", "steps", "lookback", "horizon", "pilot_noise"}
    if set(params) - allowed:
        raise ValidationError("Unknown CSI generation option")
    seed = _number(settings.get("seed", 42), "CSI seed", 0, 2**32-1, integer=True)
    groups = _number(params.get("trajectories", 32), "Trajectories", 8, 80, integer=True)
    steps = _number(params.get("steps", 48), "Steps per trajectory", 16, 192, integer=True)
    lookback = _number(params.get("lookback", 4), "Lookback", 2, 12, integer=True)
    horizon = _number(params.get("horizon", 2), "Forecast horizon", 1, 16, integer=True)
    noise = _number(params.get("pilot_noise", .08), "Pilot noise", 0, .5)
    windows = steps - lookback - horizon + 1
    if windows < 4 or windows * groups > MAX_ROWS:
        raise ValidationError("CSI requires at least four windows per trajectory and at most 5000 rows")
    fields = [f"csi_{part}_lag{lag}" for lag in range(lookback) for part in ("re", "im")]
    rows = []
    for group, seq in enumerate(np.random.SeedSequence(seed).spawn(groups)):
        rng = np.random.default_rng(seq)

        def proper_complex(n):
            return (rng.normal(size=n) + 1j * rng.normal(size=n)) / math.sqrt(2)

        # Independent trajectories with randomized static link, phase drift
        # and Doppler-like correlation. Units are normalized and dimensionless.
        warmup = 24
        innovations = proper_complex(steps + warmup)
        static = .18 * proper_complex(1)[0]
        rho = float(rng.uniform(.94, .985))
        rotation = np.exp(1j * rng.uniform(.06, .30))
        latent = np.empty(steps + warmup, dtype=complex)
        latent[0] = innovations[0]
        for k in range(1, len(latent)):
            latent[k] = rho * rotation * latent[k-1] + math.sqrt(1-rho*rho) * innovations[k]
        clean = latent[warmup:] + static
        observed = clean + noise * proper_complex(steps)
        for t in range(lookback - 1, steps - horizon):
            history = [float(z) for k in range(lookback)
                       for z in (observed[t-k].real, observed[t-k].imag)]
            target = clean[t+horizon]
            rows.append([f"trajectory-{group+1:03d}", t, *history,
                         float(target.real), float(target.imag)])
    dataset = dict(schema=DATASET_SCHEMA, source_kind=SOURCE,
                   columns=[GROUP, "observed_step", *fields, *TARGETS], rows=rows,
                   scenario=dict(seed=seed, trajectories=groups, steps=steps,
                                 lookback=lookback, horizon=horizon, pilot_noise=noise))
    cfg = dict(task="regression", algorithm="ridge", features=",".join(fields),
               targets=",".join(TARGETS), groupColumn=GROUP, seed=seed, testFraction=.25)
    return {
        "action": "csi-dataset",
        "result": {"rows": len(rows), "trajectories": groups, "horizon_steps": horizon, "lookback_steps": lookback},
        "artifacts": {"dataset": dataset, "predictor_config": cfg},
        "warnings": ["Normalized synthetic CSI, not measured RF data or a paper reproduction."],
    }


def csi_contract(dataset, cfg):
    # CSV round trips have no source metadata but retain the exact column contract.
    columns = set(dataset["columns"])
    signature = {GROUP, *TARGETS, *PERSISTENCE, "observed_step"} <= columns
    tagged = dataset.get("source_kind") == SOURCE
    if not (tagged or signature):
        return False
    if not signature or cfg["groupColumn"] != GROUP or cfg["task"] != "regression" or cfg["targets"] != TARGETS:
        raise ValidationError("CSI forecast training requires trajectory_id grouping and csi_future_re,csi_future_im targets")
    if not set(PERSISTENCE) <= set(cfg["features"]):
        raise ValidationError("CSI forecast requires both last-observed I/Q columns for the comparison")
    if any(not (name.startswith(("csi_re_lag", "csi_im_lag")) and name.rsplit("lag",1)[-1].isdigit())
           for name in cfg["features"]):
        raise ValidationError("CSI forecast features may only include historical CSI lag columns")
    return True


def csi_scores(dataset, indices, truth, predictions):
    cols = [dataset["columns"].index(x) for x in PERSISTENCE]
    last = np.asarray([[dataset["rows"][int(i)][c] for c in cols] for i in indices], dtype=float)
    energy = float(np.sum(np.square(truth)))
    if energy <= 1e-20:
        return {"csi_nmse":None, "persistence_nmse":None, "csi_gain_dB":None}
    model = float(np.sum(np.square(predictions-truth))/energy)
    persistence = float(np.sum(np.square(last-truth))/energy)
    gain = 10 * math.log10(max(persistence,1e-20)/max(model,1e-20))
    return {"csi_nmse":model, "persistence_nmse":persistence, "csi_gain_dB":gain}

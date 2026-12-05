"""Reduced Zakeri et al. data-free KD: gradient and protocol regressions."""
from copy import deepcopy
import math

import numpy as np
import pytest

from app.studio_zakeri2026 import (
    _BeamNet, _Generator, _ce, _distill, _metadata_loss, _rng,
    _import, _window, _synthetic, run_zakeri_kd,
)
from app.validators import ValidationError

_FAST = {"zakeriSeed": 42, "zakeriEpochs": 4, "zakeriGeneratorSteps": 20, "zakeriSyntheticSamples": 128}


def _central(function, array, index, eps=1e-6):
    original = array[index]
    array[index] = original + eps
    a = function()
    array[index] = original - eps
    b = function()
    array[index] = original
    return (a-b)/(2*eps)


@pytest.mark.parametrize("teacher", [True, False])
def test_beam_network_backprop_matches_finite_differences(teacher):
    net = _BeamNet(_rng(4, 2), teacher)
    x = _rng(4, 3).uniform(.1, .9, (2, 8, 48))
    y = _rng(4, 4).integers(0, 64, (2, 4))
    output, _, cache = net.forward(x)
    _, grad = _ce(output, y)
    gp, gx = net.backward(cache, grad)
    objective = lambda: _ce(net.forward(x)[0], y)[0]
    keys = ("wx", "u", "emb", "out") + (("conv",) if teacher else ())
    for key in keys:
        # Check high-signal entry so this does not trivially verify zero gradients.
        index = np.unravel_index(np.argmax(np.abs(gp[key])), gp[key].shape)
        assert gp[key][index] == pytest.approx(_central(objective, net.p[key], index), abs=2e-7)
    index = np.unravel_index(np.argmax(np.abs(gx)), gx.shape)
    assert gx[index] == pytest.approx(_central(objective, x, index), abs=2e-7)


def test_generator_backprop_matches_metadata_gradient():
    teacher = _BeamNet(_rng(23, 2), True)
    gen = _Generator(_rng(23, 3))
    target = teacher.forward(_rng(23, 4).uniform(size=(5, 8, 48)))[1]
    mu, var = target.mean(0), target.var(0)
    z = _rng(23, 5).normal(size=(5, 48))
    x, gcache = gen.forward(z)
    _, h, tcache = teacher.forward(x)
    _, dh = _metadata_loss(h, mu, var)
    _, dx = teacher.backward(tcache, dh_final=dh)
    grads = gen.backward(gcache, dx)
    objective = lambda: _metadata_loss(teacher.forward(gen.forward(z)[0])[1], mu, var)[0]
    for key in ("w1", "w2"):
        index = np.unravel_index(np.argmax(np.abs(grads[key])), grads[key].shape)
        assert grads[key][index] == pytest.approx(_central(objective, gen.p[key], index), abs=2e-7)


@pytest.mark.parametrize("mode", ["mse", "kl"])
def test_distillation_losses_and_gradients(mode):
    x = _rng(40, 2).normal(size=(3, 4, 64))
    t = _rng(40, 3).normal(size=x.shape)
    loss, grad = _distill(x, t, mode)
    assert loss > 0
    assert _distill(t.copy(), t, mode)[0] == pytest.approx(0, abs=1e-12)
    assert grad[1, 2, 3] == pytest.approx(_central(lambda: _distill(x, t, mode)[0], x, (1, 2, 3)), abs=1e-8)


def test_window_never_contains_future_frames_and_groups_disjoint():
    f = np.arange(12*48).reshape(12, 48)
    b = np.arange(12)
    xs, ys = _window(f, b)
    assert len(xs) == len(ys) == 2
    np.testing.assert_array_equal(xs[0], f[:8])
    np.testing.assert_array_equal(ys[0], b[7:11])
    dataset, provenance = _synthetic(42)
    ids = [set(a[2]) for a in dataset.values()]
    assert ids[0].isdisjoint(ids[1]) and ids[0].isdisjoint(ids[2]) and ids[1].isdisjoint(ids[2])
    assert [len(a[2]) for a in dataset.values()] == [28, 6, 6]
    assert [len(a[0]) for a in dataset.values()] == [700, 150, 150]
    assert provenance["measurement_claim"] is False


def test_seeded_experiment_is_deterministic_and_reports_real_baselines():
    a = run_zakeri_kd({"settings": _FAST})
    b = run_zakeri_kd({"settings": _FAST})
    assert a == b
    result = a["result"]
    assert a["action"] == "zakeri-kd"
    assert result["source_doi"] == "10.1109/TVT.2026.3707693"
    assert result["teacher_parameters"] > result["student_parameters"] > 0
    assert result["teacher_mac_proxy"] > result["student_mac_proxy"] > 0
    assert result["raw_training_windows_used_by_df_student"] == 0
    assert result["teacher_parameter_changes_after_freeze"] == 0
    assert result["split_group_overlap"] == 0
    assert result["metadata_loss_after"] < result["metadata_loss_before"]
    assert result["all_checks_pass"]
    assert result["test_windows"] == 150
    assert [row["horizon"] for row in a["trace"]] == [0,1,2,3]
    for model in ("teacher", "vanilla", "standard_kd", "df_mse", "df_kl"):
        for row in a["trace"]:
            assert 0 <= row[model+"_top1_pct"] <= row[model+"_top5_pct"] <= 100
        for top in (1,5):
            assert result[f"{model}_top{top}_pct"] == pytest.approx(np.mean([r[f"{model}_top{top}_pct"] for r in a["trace"]]))
    assert result["teacher_top1_pct"] > 0
    assert set(r["phase"] for r in a["training_trace"]) == {"teacher", "vanilla", "standard-kd-kl", "metadata-inversion", "df-mse", "df-kl"}
    assert all(math.isfinite(r["loss"]) for r in a["training_trace"])
    assert "not the authors'" in a["warnings"][0]


def _fixture():
    rows = []
    for i, split in enumerate(("train", "validation", "test")):
        for j in range(13):
            beam = 15 + i*3 + j % 3
            frames = np.zeros(216)
            frames[beam*3:beam*3+3] = 9.0 + i + .1*j
            power = [1.0]*64; power[beam] = 5.0
            rows.append({"sample_id": f"{i}-{j}", "group_id": f"g{i}", "split": split, "frame_index": j,
                         "lidar": frames.tolist(), "power": power})
    return {"schema": "waveflow-deepsense-v1", "scenario": 8, "source_kind": "analytical-fixture",
            "lidar_format": "scr216", "power_unit": "linear", "provenance": {"source_url": "fixture:test"},
            "samples": rows}


def test_imported_holdout_labels_have_no_effect_on_training():
    fixture = _fixture()
    a = run_zakeri_kd({"settings": _FAST, "dataset": fixture})
    changed = deepcopy(fixture)
    for r in changed["samples"]:
        if r["split"] == "test":
            r["power"] = [5.0] + [1.0]*63
    b = run_zakeri_kd({"settings": _FAST, "dataset": changed})
    assert a["result"]["dataset_source"] == "user-supplied-analytical-fixture"
    assert a["result"]["test_windows"] == 3
    assert a["metadata"] == b["metadata"]
    assert a["training_trace"] == b["training_trace"]
    assert a["result"]["teacher_parameters"] == b["result"]["teacher_parameters"]
    assert a["dataset_provenance"]["measurement_claim"] is False


def test_import_validates_frame_sequence_and_cross_split_overlap():
    fixture = _fixture()
    dataset, _ = _import(fixture)
    assert [len(v[0]) for v in dataset.values()] == [3, 3, 3]
    gap = deepcopy(fixture); gap["samples"][1]["frame_index"] = 20
    with pytest.raises(ValidationError, match="consecutive"):
        _import(gap)
    overlap = deepcopy(fixture); overlap["samples"][-1]["group_id"] = "g0"
    with pytest.raises(ValidationError, match="exactly one"):
        _import(overlap)
    duplicate = deepcopy(fixture); duplicate["samples"][-1]["lidar"] = fixture["samples"][0]["lidar"]
    with pytest.raises(ValidationError, match="Identical"):
        _import(duplicate)
    with pytest.raises(ValidationError, match="zakeriEpochs"):
        run_zakeri_kd({"settings": {"zakeriEpochs": 1000}})

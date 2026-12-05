"""Independent checks of the learned Nazar-inspired synthetic GNN policy."""
from copy import deepcopy

import numpy as np
import pytest

pytest.importorskip("flask")

from app.studio_nazar_gnn import (
    _channels, _effective, _init_network, _objective, _path_amplitude, _pilots,
    _rates, run_nazar_gnn,
)
from app.validators import ValidationError


@pytest.fixture
def project():
    return {
        "nodes": [
            {"id": "ap", "name": "BS", "type": "ap", "x": 100, "y": 100, "z": 0},
            {"id": "ris", "name": "RIS", "type": "ris", "x": 0, "y": 0, "z": 0},
            *[{"id": f"u{i}", "name": f"UE{i}", "type": "ue",
               "x": 20+5*i, "y": -20+10*i, "z": 1.5} for i in range(5)]
        ],
        "selection": {"ap": "ap", "ris": "ris"},
        "edges": [{"source": "ap", "target": "ris"}] +
                 [{"source": "ris", "target": f"u{i}"} for i in range(5)],
        "settings": {"seed": 42, "gnn_epochs": 12, "gnn_train_scenes": 32,
                     "gnn_test_scenes": 12, "gnn_elements": 16, "gnn_antennas": 4},
    }


def _complex(parts):
    return np.array(parts["real"]) + 1j * np.array(parts["imag"])


def test_pathloss_conversion_known_values():
    assert _path_amplitude(1, 30, 22) == pytest.approx(10**(-30/20))
    assert _path_amplitude(10, 30, 22) == pytest.approx(10**(-52/20))
    assert _path_amplitude(100, 32.6, 36.7) == pytest.approx(10**(-106/20))


def test_pure_los_steering_matches_analytic_ris_yz_and_bs_x():
    # Huge linear K makes noise negligible: no reliance on published dataset.
    pos = np.array([[[3., 4., 0.]]])
    bs, ris = np.array([0., 0., 5.]), np.zeros(3)
    _, hr, G = _channels(np.random.default_rng(4), pos, bs, ris, 3, 4, 1e20, 0, 0)
    atten = 10 ** (-(30 + 22 * np.log10(5))/20)
    np.testing.assert_allclose(hr[0,0], atten * np.exp(1j*np.array([0,.8,0,.8])),
                               rtol=1e-8, atol=1e-12)
    # BS is above RIS; only RIS z steering varies; BS x-direction cosine zero.
    expected_g = atten * np.exp(-1j*np.array([0,0,1,1]))[:,None] * np.ones((4,3))
    np.testing.assert_allclose(G[0], expected_g, rtol=1e-8, atol=1e-12)


def test_cascaded_complex_sum_and_interfering_user_rate():
    hd = np.array([[[.5, 1j], [1, 2]]], dtype=complex)
    hr = np.array([[[1,2], [3,4]]], dtype=complex)
    G = np.array([[[1j,2], [3,4j]]])
    v = np.array([[1j, -1]], dtype=complex)
    W = np.array([[[1, .25j], [.5j,.5]]])
    H = _effective(hd, hr, G, v)
    expected = np.array([[hd[0,u,m]+sum(hr[0,u,n]*G[0,n,m]*v[0,n] for n in range(2))
                          for m in range(2)] for u in range(2)])
    np.testing.assert_allclose(H[0], expected)
    rates = _rates(H, W)[0][0]
    for u in range(2):
        own = abs(sum(expected[u,m]*W[0,m,u] for m in range(2)))**2
        cross = abs(sum(expected[u,m]*W[0,m,1-u] for m in range(2)))**2
        assert rates[u] == pytest.approx(np.log2(1+own/(1+cross)))


def test_pilot_observations_match_analytic_effective_channel_when_noise_negligible():
    rng = np.random.default_rng(9)
    hd = np.array([[[2+1j,1], [1,2]]])
    hr = np.array([[[1j,2], [3,4]]])
    G = np.array([[[2, 3], [1j,4]]])
    masks = np.array([[1j,-1],[-1,1j]])
    observed = _pilots(rng, hd, hr, G, masks, 2, 0, 200)
    for t, mask in enumerate(masks):
        np.testing.assert_allclose(observed[:,:,t,:], _effective(hd, hr, G, mask[None,:]),
                                   atol=1e-9)


def test_manual_rate_gradient_matches_independent_finite_difference_for_all_layers():
    rng = np.random.default_rng(99)
    x = rng.normal(size=(3,2,5))
    hd = rng.normal(size=(3,2,2)) + 1j*rng.normal(size=(3,2,2))
    hr = rng.normal(size=(3,2,4)) + 1j*rng.normal(size=(3,2,4))
    G = rng.normal(size=(3,4,2)) + 1j*rng.normal(size=(3,4,2))
    p = _init_network(rng, 5, 2, 4, hidden=4)
    _, grad = _objective(x,p,hd,hr,G,gradient=True)
    for key in p:
        # Directional finite differences probe all parameters simultaneously.
        d = rng.normal(size=p[key].shape)
        eps = 1e-6
        a = dict(p, **{key: p[key]+eps*d})
        b = dict(p, **{key: p[key]-eps*d})
        fplus = _objective(x,a,hd,hr,G)[0].sum(axis=1).mean()
        fminus = _objective(x,b,hd,hr,G)[0].sum(axis=1).mean()
        assert np.sum(grad[key]*d) == pytest.approx((fplus-fminus)/(2*eps), abs=1e-6)


def test_training_is_deterministic_learned_and_immutable(project):
    original = deepcopy(project)
    rng_before = np.random.get_state()
    out = run_nazar_gnn(project)
    assert project == original
    assert out == run_nazar_gnn(project)
    rng_after = np.random.get_state()
    assert rng_before[0] == rng_after[0]
    np.testing.assert_array_equal(rng_before[1], rng_after[1])
    assert rng_before[2:] == rng_after[2:]
    assert out["action"] == "nazar-gnn"
    for row in out["rows"]:
        assert row["weight_change_l2"] > 0.01
        assert row["final_train_sum_rate_bps_hz"] > row["initial_train_sum_rate_bps_hz"]
    assert len(out["trace"]) == project["settings"]["gnn_epochs"]+1


def test_heldout_is_independent_of_train_scene_count_and_epoch_count(project):
    a = run_nazar_gnn(project)
    project["settings"].update(gnn_train_scenes=48, gnn_epochs=2)
    b = run_nazar_gnn(project)
    for out in (a,b):
        assert out["result"]["train_sha256"] != out["result"]["test_sha256"]
        assert out["artifacts"]["train_split_spawn_key"] != out["artifacts"]["test_split_spawn_key"]
    assert a["result"]["test_sha256"] == b["result"]["test_sha256"]
    assert a["result"]["train_sha256"] != b["result"]["train_sha256"]
    assert a["artifacts"]["held_out_scene_0"]["true_xyz_m"] == b["artifacts"]["held_out_scene_0"]["true_xyz_m"]


def test_independent_constraints_and_rate_replay(project):
    out = run_nazar_gnn(project)
    for variant in ("with_location", "pilot_only"):
        a = out["artifacts"]["held_out_scene_0"][variant]
        W = _complex(a["precoder_normalized"])
        phi = _complex(a["ris_coefficients"])
        H = _complex(a["effective_channel_normalized"])
        assert np.linalg.norm(W)**2 == pytest.approx(1)
        np.testing.assert_allclose(np.abs(phi), 1, atol=1e-12)
        for k, actual in enumerate(a["rate_bps_hz"]):
            own = abs(H[k] @ W[:,k])**2
            interf = a["normalized_noise_variance"] + sum(abs(H[k] @ W[:,j])**2
                      for j in range(W.shape[1]) if j != k)
            assert actual == pytest.approx(np.log2(1+own/interf), rel=1e-10)
    assert out["result"]["constraint_check_pass"]
    assert out["result"]["max_precoder_permutation_error"] < 1e-10
    assert out["result"]["max_ris_permutation_error"] < 1e-10


def test_paired_rates_consistent_and_no_gain_forcing(project):
    out = run_nazar_gnn(project)
    rows = out["artifacts"]["held_out_paired_rates"]
    r = out["result"]
    assert len(rows) == r["test_scenes"]
    for name in ("with_location", "pilot_only"):
        for metric in ("sum", "min"):
            assert r[f"{name}_{metric}_rate_bps_hz"] == pytest.approx(
                np.mean([row[f"{name}_{metric}_bps_hz"] for row in rows]))
    expected = 100*(r["with_location_sum_rate_bps_hz"]-r["pilot_only_sum_rate_bps_hz"])/r["pilot_only_sum_rate_bps_hz"]
    assert r["location_gain_percent"] == pytest.approx(expected)
    assert r["location_wins"] == sum(row["with_location_sum_bps_hz"] > row["pilot_only_sum_bps_hz"] for row in rows)
    assert out["source"]["table2_location_vs_pilot_only_gain_percent"]["downlink_power_sweep"] == 16
    assert "not a numerical target" in out["source"]["table2_status"]
    assert any("KITTI" in warning for warning in out["warnings"])


@pytest.mark.parametrize("key,value", [
    ("gnn_elements", 17), ("gnn_pilots", 16), ("gnn_epochs", 1000),
    ("gnn_downlink_dbm", float("nan")), ("gnn_test_scenes", True),
    ("gnn_location_noise_m", -1),
])
def test_input_validation(project,key,value):
    project["settings"][key] = value
    with pytest.raises(ValidationError):
        run_nazar_gnn(project)


def test_user_count_validation(project):
    project["nodes"] = project["nodes"][:3]
    project["edges"] = project["edges"][:2]
    with pytest.raises(ValidationError, match="UE nodes"):
        run_nazar_gnn(project)

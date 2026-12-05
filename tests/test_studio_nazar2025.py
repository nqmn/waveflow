"""Independent equation checks for the Nazar et al. 2025 channel reference."""

import json
import math

import numpy as np
import pytest

from app.studio_nazar2025 import run_nazar_channel
from app.validators import ValidationError


@pytest.fixture(scope="module")
def replay():
    return run_nazar_channel({})


def test_published_parameter_fixture(replay):
    r = replay["result"]
    assert replay["action"] == "nazar-channel"
    assert replay["source"]["doi"] == "10.3390/s25010075"
    assert replay["artifacts"]["bs_position_m"] == [100, 100, 0]
    assert replay["artifacts"]["ris_position_m"] == [0, 0, 0]
    assert (r["bs_antennas"], r["ris_elements"], r["user_count"]) == (8, 100, 5)
    assert (r["pilot_length"], r["pilot_subframes"]) == (15, 3)
    assert r["spacing_factor"] == 1
    assert r["spacing_wavelengths"] == pytest.approx(1/(2*math.pi), abs=1e-14)
    assert (r["downlink_dbm"], r["uplink_dbm"], r["noise_dbm"]) == (20, 5, -100)


def test_geometry_and_pathloss_independent_arithmetic(replay):
    r = replay["result"]
    assert r["bs_ris_distance_m"] == pytest.approx(math.sqrt(20000))
    assert r["bs_ris_pathloss_db"] == pytest.approx(77.3113299523038, abs=1e-10)
    assert r["ue1_bs_distance_m"] == pytest.approx(math.sqrt(97**2+96**2))
    assert r["ue1_bs_pathloss_db"] == pytest.approx(110.95626676406306, abs=1e-10)
    assert r["ue1_ris_distance_m"] == 5
    assert r["ue1_ris_pathloss_db"] == pytest.approx(45.37734009539241, abs=1e-10)
    for u in replay["user_rows"]:
        x,y,z = u["x_m"], u["y_m"], u["z_m"]
        d1 = math.sqrt((100-x)**2+(100-y)**2+z*z)
        d2 = math.sqrt(x*x+y*y+z*z)
        assert u["direct_loss_db"] == pytest.approx(32.6+36.7*math.log10(d1), abs=1e-10)
        assert u["ris_user_loss_db"] == pytest.approx(30+22*math.log10(d2), abs=1e-10)
    rows = {r["metric"]: r for r in replay["rows"]}
    assert rows["BS-RIS path loss conversion"]["actual"] == pytest.approx(
        10**(-77.3113299523038/10), rel=1e-12
    )
    assert rows["UE1-BS path loss conversion"]["actual"] == pytest.approx(
        10**(-110.95626676406306/10), rel=1e-12
    )


def test_rician_power_fractions(replay):
    r = replay["result"]
    assert r["rician_k_linear"] == 10
    assert r["rician_los_power_fraction"] == pytest.approx(10/11, abs=1e-12)
    assert r["rician_nlos_power_fraction"] == pytest.approx(1/11, abs=1e-12)
    assert r["rician_los_power_fraction"]+r["rician_nlos_power_fraction"] == pytest.approx(1)
    pure_scatter = run_nazar_channel({"settings":{"nazarRicianK":0}})["result"]
    assert pure_scatter["rician_los_power_fraction"] == 0
    assert pure_scatter["rician_nlos_power_fraction"] == 1


def test_steering_sign_axis_and_precise_continuous_map(replay):
    rows = {r["metric"]: r for r in replay["rows"]}
    assert rows["BS adjacent phase"]["actual"] == pytest.approx(-math.sqrt(.5), abs=1e-12)
    assert rows["RIS UE1 adjacent y phase"]["actual"] == pytest.approx(.8, abs=1e-12)
    assert rows["RIS UE1 adjacent z phase"]["actual"] == pytest.approx(0, abs=1e-12)
    assert rows["Full 3D steering formula error"]["actual"] < 1e-11
    assert rows["LoS G rank"]["actual"] == 1
    assert rows["UE1 ideal LoS coherent sum"]["actual"] == pytest.approx(100)
    grid = np.asarray(replay["artifacts"]["continuous_ris_phase_grid_deg"])
    expected_angle = (np.degrees(np.arange(10)*(math.sqrt(.5)-.8)) % 360)
    assert grid.shape == (10,10)
    assert np.allclose(grid, expected_angle[None,:], atol=1e-10)
    assert "phases" not in replay  # No misleading discrete-phase palette.


def test_tiny_complex_fixture_catches_eq14_index_mismatch(replay):
    r = replay["result"]
    assert r["tiny_sinr_u1"] == pytest.approx(16/201, abs=1e-12)
    assert r["tiny_sinr_u2"] == pytest.approx(260/6, abs=1e-12)
    assert r["tiny_sum_rate_bps_hz"] == pytest.approx(
        math.log2(1+16/201)+math.log2(1+260/6), abs=1e-12
    )
    metrics = {row["metric"]:row["actual"] for row in replay["rows"]}
    assert metrics["Tiny receiver 1 desired power"] == pytest.approx(16)
    assert metrics["Tiny receiver 1 interference power"] == pytest.approx(200)
    assert metrics["Tiny receiver 2 desired power"] == pytest.approx(260)
    assert metrics["Tiny receiver 2 interference power"] == pytest.approx(5)
    assert any("Eq. 14 prints inconsistent" in w for w in replay["warnings"])


def test_mrt_baseline_and_pilot_shape(replay):
    r = replay["result"]
    assert r["transmit_power_w"] == pytest.approx(.1, abs=1e-12)
    assert r["noise_w"] == pytest.approx(1e-13, rel=1e-12)
    assert r["pilot_orthogonality_error"] < 1e-12
    assert r["pilot_reconstruction_error"] < 1e-12
    assert r["noisy_pilot_rmse"] > r["pilot_reconstruction_error"]
    assert np.shape(replay["artifacts"]["uplink_received_pilot_real"]) == (8,15)
    assert np.shape(replay["artifacts"]["uplink_received_pilot_imag"]) == (8,15)
    assert replay["artifacts"]["channel_shapes"] == {
        "direct":[5,8], "ris_user":[5,100], "ris_bs":[8,100], "effective":[5,8]
    }
    assert r["illustrative_sum_rate_bps_hz"] == pytest.approx(2.8373521021716503, rel=1e-10)
    assert r["illustrative_sum_rate_bps_hz"] == pytest.approx(
        sum(u["rate_bps_hz"] for u in replay["user_rows"])
    )
    for u in replay["user_rows"]:
        gamma = u["desired_w"]/(u["interference_w"]+r["noise_w"])
        assert u["sinr_db"] == pytest.approx(10*math.log10(gamma), abs=1e-12)
        assert u["rate_bps_hz"] == pytest.approx(math.log2(1+gamma), abs=1e-12)


def test_fixed_channel_power_sweep_and_editable_settings(replay):
    y = [p["y"] for p in replay["trace"]]
    assert len(y) == 9
    assert np.all(np.diff(y) >= 0)
    assert y[-1] == pytest.approx(replay["result"]["illustrative_sum_rate_bps_hz"])
    edited = run_nazar_channel({"settings":{
        "nazarDownlinkDbm":10, "nazarPilotLength":20, "nazarUplinkDbm":0
    }})
    assert edited["result"]["pilot_subframes"] == 4
    assert np.shape(edited["artifacts"]["uplink_received_pilot_real"]) == (8,20)
    assert edited["result"]["transmit_power_w"] == pytest.approx(.01)
    assert edited["result"]["illustrative_sum_rate_bps_hz"] == pytest.approx(y[4])
    assert edited["result"]["all_checks_pass"]


def test_seed_repeat_and_noise_stream_isolation(replay):
    original = np.random.get_state()
    try:
        np.random.seed(679)
        state = np.random.get_state()
        repeated = run_nazar_channel({})
        after = np.random.get_state()
        assert all(np.array_equal(a,b) for a,b in zip(state,after))
    finally:
        np.random.set_state(original)
    assert repeated == replay
    changed = run_nazar_channel({"settings":{"nazarSeed":43}})
    assert changed["result"]["illustrative_sum_rate_bps_hz"] != replay["result"]["illustrative_sum_rate_bps_hz"]
    assert changed["result"]["tiny_sinr_u1"] == replay["result"]["tiny_sinr_u1"]
    assert changed["result"]["all_checks_pass"]


@pytest.mark.parametrize("settings", [
    {"nazarPilotLength":12}, {"nazarPilotLength":1}, {"nazarSeed":True}, {"nazarSeed":-1},
    {"nazarNoiseDbm":float("inf")}, {"nazarRicianK":-1}, {"nazarDownlinkDbm":60.1},
])
def test_invalid_settings(settings):
    with pytest.raises(ValidationError):
        run_nazar_channel({"settings":settings})


def test_all_rows_are_explicit_and_json_safe(replay):
    r = replay["result"]
    assert r["all_checks_pass"]
    assert r["checks_passed"] == r["checks_total"] == len(replay["rows"]) == 35
    assert all(row["pass"] for row in replay["rows"])
    assert any("No original KITTI data" in warning for warning in replay["warnings"])
    assert any("not half-wavelength" in warning for warning in replay["warnings"])
    json.dumps(replay, allow_nan=False)

"""Independent checks for the illustrative SiGMA synchronized reference."""
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from app.studio_sigma2026 import run_sigma_isac, _wall_intersection
from app.validators import ValidationError


def _project(**settings):
    return {
        "nodes": [
            {"id": "AP1", "type": "ap", "x": 0, "y": -12, "z": 3,
             "params": {"freqGHz": 60}},
            {"id": "RIS1", "type": "ris", "x": 16, "y": 0, "z": 4,
             "params": {"freqGHz": 60, "arraySize": 32, "bits": 2, "normalAngle": 180,
                        "sigmaReflectionAmplitude": .8}},
            {"id": "UE1", "type": "ue", "x": 0, "y": 4, "z": 1.5},
            {"id": "W1", "type": "wall", "x": -1, "y": -3, "z": 0,
             "params": {"endX": 2.8, "endY": -3, "height": 8}},
            {"id": "LID1", "type": "lidar", "x": 16, "y": 0, "z": 4,
             "params": {"range": 35, "noiseStd": .035}},
            {"id": "RAD1", "type": "radar", "x": 16, "y": 0, "z": 4,
             "params": {"freqGHz": 77, "range": 60}},
        ],
        "edges": [], "settings": {"seed": 42, **settings},
        "selection": {"ap": "AP1", "ris": "RIS1", "ue": "UE1"},
        "action": "sigma-isac",
    }


@pytest.fixture(scope="module")
def nominal():
    return run_sigma_isac(_project())


def _complex(values):
    return np.array([complex(v["real"], v["imag"]) for v in values])


def _position(value):
    return np.array([value[k] for k in ("x", "y", "z")])


def test_sigma_nominal_frames_and_source_metadata(nominal):
    r = nominal["result"]
    assert nominal["action"] == "sigma-isac"
    assert r["frame_count"] == 24
    assert r["direct_nlos_frames"] == 15
    assert r["direct_los_frames"] == 9
    assert r["ris_available_frames"] == r["lidar_detected_frames"] == r["radar_detected_frames"] == 24
    assert r["physical_elements"] == 32**2
    assert r["transmit_antennas"] == 16 and r["receive_antennas"] == 1
    assert r["frequency_GHz"] == 60 and r["reflection_amplitude"] == .8
    assert r["source_benchmark_comparable"] is False
    assert r["paper_ng_at_5_context"] == .84
    assert r["paper_top5_accuracy_context"] == .8163
    assert r["paper_frames"] == 2616 and r["paper_trajectories"] == 50
    assert nominal["source"]["identifier"] == "arXiv:2611.20665v1"
    assert nominal["source"]["code_url"] == "https://github.com/Trans-cending/SiGMA"
    assert json.dumps(nominal, allow_nan=False)


def test_sigma_synchronized_pose_and_timestamps(nominal):
    assert nominal["result"]["synchronized_frames"]
    assert len(nominal["rows"]) == len(nominal["radar"]) == len(nominal["trace"]) == 24
    for i, (frame, row, radar, trace) in enumerate(zip(
        nominal["artifacts"]["frames"], nominal["rows"], nominal["radar"], nominal["trace"],
    )):
        assert frame["time_s"] == trace["x"] == row["time_s"] == radar["time_s"] == i*.25
        for modality in ("position_record", "radar", "lidar", "channel"):
            for key in ("site_id", "trajectory_id", "frame_id", "time_s"):
                assert frame[key] == frame[modality][key]
        pose = frame["actor"]["position"]
        assert frame["position_record"]["position"] == pose
        assert _position(pose) == pytest.approx([1.4*i*.25, 4, 1.5])
        assert all(p["frame_id"] == frame["frame_id"] and p["time_s"] == frame["time_s"]
                   for p in frame["lidar"]["points"])
        assert trace["direct_available"] == int(frame["channel"]["direct_los"])
        assert trace["y"] == row["ng_at_5"]
    assert nominal["point_cloud"] == nominal["artifacts"]["frames"][0]["lidar"]["points"]


def test_sigma_independent_label_and_gain_replay(nominal):
    """Independently rank saved powers and recompute Eq. 5."""
    collected = {k: [] for k in (1, 5, 20, 256)}
    hits = []
    for frame in nominal["artifacts"]["frames"]:
        channel = frame["channel"]
        powers = np.array(channel["ris_only_gain_linear"])
        ranked = frame["ranked_candidates"]
        assert sorted(ranked) == list(range(256))
        assert channel["ris_only_label"] == int(np.argmax(powers))
        assert channel["effective_label"] == int(np.argmax(channel["effective_gain_linear"]))
        hits.append(int(np.argmax(powers)) in ranked[:5])
        for k in collected:
            gain = max(powers[ranked[:k]]) / max(powers)
            assert 0 <= gain <= 1 + 1e-12
            assert frame["ng"][str(k)] == pytest.approx(gain, abs=1e-12)
            collected[k].append(gain)
        assert frame["ng"]["1"] <= frame["ng"]["5"] <= frame["ng"]["20"] <= frame["ng"]["256"]
    r = nominal["result"]
    for label, k in [("ng_at_1", 1), ("ng_at_5", 5), ("ng_at_20", 20), ("ng_all_ranked", 256)]:
        assert r[label] == pytest.approx(np.mean(collected[k]))
    assert r["top5_accuracy"] == pytest.approx(np.mean(hits))
    assert r["ng_at_1"] == pytest.approx(.9366369507663, abs=1e-9)
    assert r["ng_monotone"]


def test_sigma_independent_components_and_quantization(nominal):
    frame = nominal["artifacts"]["frames"][0]
    channel = frame["channel"]
    h_sr = _complex(channel["h_sr_times_fixed_tx"])
    h_ru = _complex(channel["h_ru_hermitian_forward"])
    states = np.asarray(nominal["phases"]["phase_grid"]["phase_states"])
    assert states.shape == (32, 32)
    assert set(states.flatten()) <= {0, 1, 2, 3}
    config = np.exp(1j * states.ravel() * np.pi/2)
    q = channel["ris_only_label"]
    assert sum(a*b*c for a,b,c in zip(config,h_sr,h_ru)) == pytest.approx(
        _complex(channel["ris_complex"])[q], rel=1e-12, abs=1e-16)
    # Independently reconstruct the plane-wave codebook from exported geometry.
    site = nominal["artifacts"]["site"]
    n = _position(site["panel_normal"])
    tangent = np.array([-n[1], n[0], 0.])
    offsets = np.asarray(nominal["artifacts"]["codebook"]["panel_offsets_m"])
    wavenumber = 2*math.pi*60e9/299792458.
    incidence = -_position(site["tx_fixed_direction"])
    reconstructed = []
    for candidate in nominal["artifacts"]["codebook"]["candidates"]:
        a = math.radians(candidate["azimuth_deg"])
        e = math.radians(candidate["elevation_deg"])
        departure = math.cos(e)*(math.cos(a)*n+math.sin(a)*tangent) + [0,0,math.sin(e)]
        phases = -wavenumber*(offsets @ (incidence+departure))
        rounded = np.round((phases % (2*math.pi))/(math.pi/2))*(math.pi/2)
        reconstructed.append(abs(sum(np.exp(1j*rounded)*h_sr*h_ru))**2)
    assert np.asarray(reconstructed) == pytest.approx(channel["ris_only_gain_linear"], rel=1e-10, abs=1e-22)
    assert int(np.argmax(reconstructed)) == q
    for key in ("max_component_sum_relative_error", "max_coherent_power_relative_error",
                "max_label_oracle_relative_error", "max_matched_phase_relative_error",
                "max_normalized_bound_violation"):
        assert nominal["result"][key] < 1e-10


def test_sigma_opaque_wall_and_coherent_effective_channel(nominal):
    for frame in nominal["artifacts"]["frames"]:
        ch = frame["channel"]
        ris, effective = np.array(ch["ris_only_gain_linear"]), np.array(ch["effective_gain_linear"])
        direct = complex(ch["direct_complex"]["real"], ch["direct_complex"]["imag"])
        if not ch["direct_los"]:
            assert direct == 0
            assert effective == pytest.approx(ris, abs=1e-24)
        else:
            assert abs(direct) > 0
            # Interference must obey the coherent triangle inequality for every q.
            assert np.all(effective <= (np.sqrt(ris) + abs(direct))**2 + 1e-24)
            assert np.all(effective >= (np.sqrt(ris) - abs(direct))**2 - 1e-24)
            assert not np.allclose(ris, effective, rtol=1e-10, atol=1e-24)
    ch = nominal["artifacts"]["frames"][0]["channel"]
    assert _complex(ch["effective_complex"]) == pytest.approx(_complex(ch["ris_complex"]), abs=1e-20)


def test_sigma_radar_monostatic_range_doppler(nominal):
    site = nominal["artifacts"]["site"]
    radar_origin = _position(site["radar"])
    wavelength = 299792458. / 77e9
    for f, radar in zip(nominal["artifacts"]["frames"], nominal["radar"]):
        displacement = _position(f["actor"]["position"]) - radar_origin
        distance = np.linalg.norm(displacement)
        velocity = _position(f["actor"]["velocity_m_s"])
        expected = (velocity @ displacement) / distance
        assert radar["range_m"] == pytest.approx(distance)
        assert radar["radial_velocity_m_s"] == pytest.approx(expected)
        assert radar["doppler_Hz"] == pytest.approx(-2*expected/wavelength)
        assert radar["doppler_Hz"] > 0


def test_sigma_1024_configurations_context_and_validation():
    output = run_sigma_isac(_project(sigmaCodebook=1024, frames=4))
    r = output["result"]
    assert r["codebook_size"] == 1024
    assert r["candidate_angular_side"] == 32
    assert r["physical_elements"] == 1024
    assert r["paper_ng_at_5_context"] == .78
    assert r["paper_top5_accuracy_context"] == .7351
    assert len(output["artifacts"]["codebook"]["candidates"]) == 1024
    assert r["ng_all_ranked"] == pytest.approx(1)
    assert r["max_label_oracle_relative_error"] < 1e-10


def test_sigma_failed_detection_counts_zero():
    p = _project(frames=4)
    p["nodes"][4]["params"]["range"] = 1
    p["nodes"][5]["params"]["range"] = 1
    output = run_sigma_isac(p)
    r = output["result"]
    assert r["lidar_detected_frames"] == 0
    assert r["radar_detected_frames"] == 0
    assert r["ng_evaluable_frames"] == 4
    assert r["ng_at_1"] == r["ng_at_5"] == r["ng_at_20"] == r["ng_all_ranked"] == r["top5_accuracy"] == 0
    assert output["point_cloud"] == []
    assert all(f["ranked_candidates"] == [] for f in output["artifacts"]["frames"])
    assert all(d["range_m"] is None and d["doppler_Hz"] is None for d in output["radar"])


def test_sigma_zero_ris_power_is_not_counted_as_a_correct_label():
    p = _project(frames=4)
    p["nodes"][1]["params"]["sigmaReflectionAmplitude"] = 0
    output = run_sigma_isac(p)
    r = output["result"]
    assert r["ng_evaluable_frames"] == 0 and r["ris_available_frames"] == 0
    assert r["ng_at_5"] is None and r["top5_accuracy"] is None
    assert all(row["label"] is None and row["ris_best_gain_dB"] is None for row in output["rows"])
    assert output["phases"] is None


def test_sigma_wall_geometry_intersections():
    wall = (np.array([0., -1.]), np.array([0., 1.]), 0., 2.)
    point = np.array
    assert _wall_intersection(point([-1.,0.,1.]), point([1.,0.,1.]), wall)
    assert not _wall_intersection(point([-1.,0.,3.]), point([1.,0.,3.]), wall)
    assert not _wall_intersection(point([-1.,2.,1.]), point([1.,2.,1.]), wall)
    assert _wall_intersection(point([0.,-2.,1.]), point([0.,2.,1.]), wall)
    assert not _wall_intersection(point([0.,2.,1.]), point([0.,3.,1.]), wall)
    assert _wall_intersection(point([0.,0.,-1.]), point([0.,0.,3.]), wall)


def test_sigma_repeatability_and_seed_isolation():
    p = _project(frames=3)
    before = np.random.get_state()
    a = run_sigma_isac(p)
    b = run_sigma_isac(deepcopy(p))
    after = np.random.get_state()
    assert a == b
    assert before[0] == after[0] and np.array_equal(before[1], after[1]) and before[2:] == after[2:]
    p["settings"]["seed"] = 43
    c = run_sigma_isac(p)
    assert c["point_cloud"] != a["point_cloud"]
    assert [f["channel"] for f in c["artifacts"]["frames"]] == [f["channel"] for f in a["artifacts"]["frames"]]


@pytest.mark.parametrize("settings", [
    {"sigmaCodebook": 257}, {"frames": 49}, {"frameInterval": 0},
    {"sigmaAzFov": 90}, {"seed": True}, {"sigmaVelocityX": float("nan")},
])
def test_sigma_invalid_settings(settings):
    with pytest.raises(ValidationError):
        run_sigma_isac(_project(**settings))


def test_sigma_ap_panel_orientation_validation():
    p = _project(frames=2)
    p["nodes"][1]["params"]["normalAngle"] = 0
    with pytest.raises(ValidationError, match="front"):
        run_sigma_isac(p)


def test_sigma_mismatched_frequency_and_zero_length_wall_validation():
    p = _project(frames=2)
    p["nodes"][0]["params"]["freqGHz"] = 28
    with pytest.raises(ValidationError, match="frequencies"):
        run_sigma_isac(p)
    p = _project(frames=2)
    p["nodes"][3]["params"]["endX"] = -1
    with pytest.raises(ValidationError, match="nonzero length"):
        run_sigma_isac(p)

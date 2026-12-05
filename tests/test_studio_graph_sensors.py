"""Independent checks of the bounded reusable sensor graph source handlers."""
import json
import math

import numpy as np
import pytest

from app.studio_graph_sensors import HANDLERS
from app.validators import ValidationError


def node(kind, ident, xyz=(0, 0, 0), **params):
    return dict(id=ident, name=ident, type=kind, x=xyz[0], y=xyz[1], z=xyz[2], params=params)


def run(sensor, *scene, seed=42, selection=None, inputs=None):
    nodes = [sensor, *scene]
    ctx = {"data": {}, "nodes": nodes, "edges": [], "settings": {"seed": seed},
           "selection": selection or {}}
    output, summary = HANDLERS[sensor["type"]](sensor, inputs or {}, ctx)
    if sensor["type"] not in {"wall", "human"}:
        assert "sensor-out" in output
        artifact = output["sensor-out"]
        assert artifact["kind"] == "observations"
        for val in artifact["value"]["features"].values():
            assert isinstance(val, (int, float)) and math.isfinite(val)
        json.dumps(artifact, allow_nan=False)
        return artifact["value"]
    assert output == {}
    return summary


def replay(kind, record, **params):
    return node(kind, "sensor", mode="replay", replayJson=json.dumps({
        "schema": "waveflow-sensor-replay-v1", "sensor_type": kind, "record": record,
        "source": "test fixture (not measured)"}), **params)


def test_sensor_catalog_context_and_wall_geometry():
    human = run(node("human", "H", xyz=(1, 2, 0), height=1.8))
    wall = run(node("wall", "W", xyz=(2, 1, 0.2), endX=5, endY=1, height=2.4, attenuationDb=22))
    assert human["height_m"] == 1.8
    assert wall["height_m"] == pytest.approx(2.4)
    assert wall["start_xyz_m"] == [2, 1, 0.2]
    assert wall["end_xyz_m"] == [5, 1, 0.2]
    assert wall["rf_attenuation_db"] == 22
    with pytest.raises(ValidationError, match="nonzero length"):
        run(node("wall", "bad", endX=0, endY=0))


def test_lidar_unassociated_no_truth_and_independent_stats():
    sensor = node("lidar", "L", xyz=(0, 0, 1), range=20, groundZ=0.0, noiseStd=.025)
    target = node("human", "H", xyz=(4, 2, 0))
    value = run(sensor, target)
    raw, f = value["raw"], value["features"]
    points = np.array(raw["points_xyz_m"])
    assert value["provenance"]["association"] == "unassociated"
    assert set(raw) == {"points_xyz_m", "sensor_xyz_m", "ground_z_m", "max_range_m", "noise_std_m", "seed", "nominal_scan_rate_hz"}
    assert len(points) > 144  # clutter/floor plus target
    assert f["lidar_point_count"] == len(points)
    assert f["lidar_centroid_x_m"] == pytest.approx(points[:, 0].mean())
    ranges = np.linalg.norm(points - [0, 0, 1], axis=1)
    assert f["lidar_range_min_m"] == pytest.approx(ranges.min())
    assert f["lidar_range_median_m"] == pytest.approx(np.median(ranges))
    assert f["lidar_range_max_m"] <= 20
    assert "human" not in raw and "labels" not in raw


def test_lidar_rng_isolation_and_stable_sensor_id_streams():
    sensor, h = node("lidar", "L"), node("human", "H", xyz=(4, 2, 0))
    old = np.random.get_state()
    one = run(sensor, h)
    new = np.random.get_state()
    assert old[0] == new[0] and np.array_equal(old[1], new[1]) and old[2:] == new[2:]
    assert one == run(sensor, h)
    assert one != run(sensor, h, seed=43)
    assert one["raw"]["points_xyz_m"] != run({**sensor, "id": "OTHER"}, h)["raw"]["points_xyz_m"]


def test_lidar_associated_occlusion_range_and_no_detection_output():
    s = node("lidar", "L", xyz=(0, 0, 1), association="known-target", range=15, noiseStd=0)
    h = node("human", "H", xyz=(4, 0, 0))
    wall = node("wall", "W", xyz=(2, -10, 0), endX=2, endY=10, height=3)
    detected = run(s, h)
    assert detected["features"]["lidar_point_count"] == 144
    assert detected["features"]["lidar_centroid_x_m"] == pytest.approx(4, abs=.10)
    assert detected["provenance"]["association"] == "known-target"
    assert run(s, h, wall)["features"] == {"lidar_point_count": 0}
    assert run(s, node("human", "Far", xyz=(50, 0, 0)))["features"] == {"lidar_point_count": 0}
    assert run(s)["features"] == {"lidar_point_count": 0}


def test_lidar_validated_replay_and_prefix():
    record = {"points_xyz_m": [[1, 0, 0], [3, 0, 0], [5, 0, 0]]}
    value = run(replay("lidar", record, featurePrefix="first"))
    assert value["provenance"]["mode"] == "replay"
    assert value["feature_prefix"] == "first"
    assert value["features"]["first_range_median_m"] == 3
    assert value["features"]["first_centroid_x_m"] == 3
    assert value["raw"]["points_xyz_m"] == record["points_xyz_m"]
    with pytest.raises(ValidationError, match="beyond"):
        run(replay("lidar", record, range=2))
    with pytest.raises(ValidationError, match="unassociated"):
        run(replay("lidar", record, association="known-target"))


@pytest.mark.parametrize("points", [[[float("nan"), 0, 0]], [[True, 0, 0]], [[0, 0]], [[0, 0, 0]] * 1501])
def test_lidar_replay_rejects_bad_point_data(points):
    with pytest.raises(ValidationError):
        run(replay("lidar", {"points_xyz_m": points}))


def test_radar_monostatic_known_association_and_doppler_sign():
    s = node("radar", "R", freqGHz=77, targetVelocityX=-3, targetVelocityY=-4)
    ue = node("ue", "U", xyz=(30, 40, 0))
    v = run({**s, "params": {**s["params"], "range": 60}}, ue)
    f = v["features"]
    assert f["radar_detected"] == 1
    assert f["radar_range_m"] == 50
    assert f["radar_radial_velocity_m_s"] == pytest.approx(-5)
    assert f["radar_doppler_Hz"] == pytest.approx(2 * 5 * 77e9 / 299792458)
    assert v["provenance"]["association"] == "known-target"
    assert run(s, ue)["features"] == {"radar_detected": 0}
    assert run(s)["features"] == {"radar_detected": 0}


def test_radar_human_center_blocked_only_finite_height():
    s = node("radar", "R", xyz=(0, 0, 2))
    h = node("human", "H", xyz=(4, 0, 0), height=2, velocityX=2)
    wall = node("wall", "W", xyz=(2, -2, 0), endX=2, endY=2, height=3)
    assert run(s, h, wall)["features"] == {"radar_detected": 0}
    short = {**wall, "params": {**wall["params"], "height": .4}}
    f = run(s, h, short)["features"]
    assert f["radar_range_m"] == pytest.approx(math.sqrt(17))
    assert f["radar_radial_velocity_m_s"] == pytest.approx(8 / math.sqrt(17))
    assert f["radar_doppler_Hz"] < 0


def test_radar_replay_values_and_detection_schema():
    value = run(replay("radar", {"detected": True, "range_m": 12, "radial_velocity_m_s": 2}, freqGHz=30))
    assert value["features"]["radar_doppler_Hz"] == pytest.approx(-4 * 30e9 / 299792458)
    assert value["provenance"]["association"] == "user-declared"
    assert run(replay("radar", {"detected": False}))["features"] == {"radar_detected": 0}
    with pytest.raises(ValidationError):
        run(replay("radar", {"detected": False, "range_m": 12}))
    with pytest.raises(ValidationError):
        run(replay("radar", {"detected": True, "range_m": True, "radial_velocity_m_s": 2}))


def test_camera_pinhole_world_frame_detection_and_fov():
    s = node("camera", "C", yawDeg=0, horizontalFovDeg=90, verticalFovDeg=90)
    ue = node("ue", "U", xyz=(4, -2, 1))
    value = run(s, ue)
    f = value["features"]
    assert f["camera_detected"] == 1
    assert f["camera_azimuth_deg"] == pytest.approx(math.degrees(math.atan2(-2, 4)))
    assert f["camera_elevation_deg"] == pytest.approx(math.degrees(math.atan2(1, math.sqrt(20))))
    assert f["camera_u_norm"] == pytest.approx(.5)
    assert f["camera_v_norm"] == pytest.approx(.25)
    assert "range_m" not in value["raw"] and "image" not in value["raw"]
    assert run(s, node("ue", "behind", xyz=(-4, 0, 0)))["features"] == {"camera_detected": 0}
    assert run(s, node("ue", "outside", xyz=(1, 4, 0)))["features"] == {"camera_detected": 0}
    assert run(s, node("ue", "U", xyz=(4, 0, 0)), node("wall", "W", xyz=(2, -2, -1), endX=2, endY=2))["features"] == {"camera_detected": 0}


def test_camera_replay_world_orientation_and_invalid_fov():
    c = replay("camera", {"detected": True, "azimuth_deg": 90, "elevation_deg": 20}, yawDeg=90, pitchDeg=20)
    f = run(c)["features"]
    assert f["camera_u_norm"] == pytest.approx(0, abs=1e-12)
    assert f["camera_v_norm"] == pytest.approx(0, abs=1e-12)
    with pytest.raises(ValidationError, match="outside"):
        run({**c, "params": {**c["params"], "yawDeg": -90}})


def test_target_resolution_human_priority_selection_and_conflicts():
    s = node("radar", "R")
    u1 = node("ue", "U1", xyz=(5, 0, 0))
    u2 = node("ue", "U2", xyz=(10, 0, 0))
    h = node("human", "H", xyz=(3, 0, 0), height=2)
    assert run(s, u1, u2, selection={"ue": "U2"})["features"]["radar_range_m"] == 10
    assert run(s, u1, u2, h, selection={"ue": "U2"})["features"]["radar_range_m"] == pytest.approx(math.sqrt(10))
    assert run({**s, "params": {"target": "U2"}}, u1, u2, h)["features"]["radar_range_m"] == 10
    assert run({**s, "params": {"target": "none"}}, u1, h)["features"] == {"radar_detected": 0}
    with pytest.raises(ValidationError, match="explicitly"):
        run(s, u1, u2)
    with pytest.raises(ValidationError, match="resolve"):
        run({**s, "params": {"target": "xyz"}}, u1)


@pytest.mark.parametrize("kind,params", [
    ("lidar", {"noiseStd": float("inf")}), ("radar", {"freqGHz": 0}),
    ("camera", {"horizontalFovDeg": 180}), ("camera", {"featurePrefix": "bad name"}),
    ("radar", {"mode": "remote"}), ("lidar", {"mode": "replay", "replayJson": "/tmp/x"}),
])
def test_sensor_params_reject_invalid_modes_and_limits(kind, params):
    with pytest.raises(ValidationError):
        run(node(kind, "S", **params))


def test_source_nodes_reject_wire_input():
    with pytest.raises(ValidationError, match="do not accept"):
        run(node("lidar", "L"), inputs={"sensor-in": [{"kind": "observations", "value": {}}]})

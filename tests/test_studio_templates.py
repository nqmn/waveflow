"""End-to-end frozen reference catalog checks, separate from physical model tests."""
from copy import deepcopy
import json
import math

import pytest

pytest.importorskip("flask")
from app import create_app


EXPECTED_FAILURES = {
    "09-johari-2025": {"ber_off", "ber_on"},
    "11-vordonis-2025": {
        "outdoor_model_min_margin_dB", "indoor_model_max_error_deg",
        "indoor_adaptive_min_model_unresolved_count",
    },
}
IDS = [
    "01-single-ris", "02-phase-quantization", "03-multi-ris-selection",
    "04-cooperative-multi-ris", "05-lidar-human", "06-dynamic-tracking",
    "07-ml-beamforming", "08-simris-published", "09-johari-2025",
    "10-liu-2024", "11-vordonis-2025",
    "12-nazar-channel", "13-nazar-gnn", "14-deepsense-lidar",
    "15-zakeri-kd", "16-sigma-isac", "17-jrdb-human",
    "18-csi-basic", "19-csi-mobility", "20-csi-multi-ris",
    "21-csi-lidar", "22-csi-predictive-beam",
]
PREFIX = "/studio/api/templates"


def assert_same_reference_run(a, b):
    """Exact equality of every scientific output, model, split and artifact.

    Only the CSI predictor's measured wall-clock durations vary by design.
    Require their presence and validity, then remove those specific fields
    so differences elsewhere (including any phase, dataset, model or metric)
    still fail reproduction. No physical tolerance is widened.
    """
    def comparable(run):
        run = deepcopy(run)
        if run["action"] == "csi-forecast":
            results = [run["result"]]
            if "csi_only_ablation" in run["artifacts"]:
                results.append(run["artifacts"]["csi_only_ablation"]["result"])
            for result in results:
                for field in ("training_ms", "inference_ms", "inference_latency_ms_per_row"):
                    duration = result.pop(field)
                    assert math.isfinite(duration) and duration >= 0, (field, duration)
        return run

    assert comparable(a) == comparable(b)


def assert_same_reference_report(a, b):
    """Include validation status, fingerprints, and each individual check."""
    assert_same_reference_run(a["run"], b["run"])
    assert {k: v for k, v in a.items() if k != "run"} == {
        k: v for k, v in b.items() if k != "run"
    }


@pytest.fixture
def client():
    return create_app().test_client()


def get(client, slug):
    response = client.get(f"{PREFIX}/{slug}")
    assert response.status_code == 200
    return response.get_json()["template"]


def validate(client, t, **extra):
    r = client.post(f"{PREFIX}/validate", json={
        "template_id": t["id"], "project": t["project"], **extra,
    })
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_catalog_is_complete_and_read_only(client):
    r = client.get(PREFIX)
    assert r.status_code == 200
    assert [t["id"] for t in r.get_json()["templates"]] == IDS
    assert all("project" not in t for t in r.get_json()["templates"])
    for id in IDS:
        t = get(client, id)
        assert t["source"] and t["limitations"] and t["checks"]
        assert t["template_version"] == 1
        assert all(c["formula"] and c["tolerance"] >= 0 for c in t["checks"])
    assert client.post(f"{PREFIX}/{IDS[0]}", json={}).status_code == 405


@pytest.mark.parametrize("id", IDS)
def test_reference_baseline(client, id):
    t = get(client, id)
    r = validate(client, t)
    assert r["modified"] is False
    assert r["reference_fingerprint"] == r["project_fingerprint"]
    assert r["run"]["action"] == t["action"]
    failed = {c["path"].removeprefix("result.") for c in r["checks"] if not c["passed"]}
    if id in ("14-deepsense-lidar", "17-jrdb-human"):
        assert r["status"] == "data_required"
        assert not r["passed"]
        assert all(c["status"] == "not_run" and c["actual"] is None for c in r["checks"])
    else:
        assert failed == EXPECTED_FAILURES.get(id, set())
        assert r["passed"] == (not failed)
        assert r["status"] == ("fail" if failed else "pass")
    assert len(r["checks"]) == len(t["checks"])
    assert all("actual" in c and c["formula"] for c in r["checks"])


def test_project_edits_cannot_change_frozen_expected_values(client):
    t = get(client, IDS[0])
    original = deepcopy(t)
    t["project"]["nodes"][1]["x"] = 6
    r = validate(client, t, checks=[{"expected": 0}], action="paper")
    assert r["modified"]
    assert not r["passed"]
    assert r["run"]["action"] == original["action"]
    assert r["checks"][0]["expected"] == original["checks"][0]["expected"]
    assert r["project_fingerprint"] != r["reference_fingerprint"]
    assert get(client, IDS[0]) == original
    assert validate(client, original)["passed"]


def test_layout_changes_are_not_physics_edits(client):
    t = get(client, IDS[0])
    t["project"]["nodes"][0]["dx"] += 100
    t["project"]["name"] += " copy"
    t["project"]["edges"][0]["id"] += "-new"
    assert validate(client, t)["modified"] is False


def test_unknown_or_missing_template_rejected(client):
    assert client.get(f"{PREFIX}/unknown").status_code == 404
    for request in ({}, {"template_id": "../studio"}, {"template_id": IDS[0]}):
        assert client.post(f"{PREFIX}/validate", json=request).status_code == 400


@pytest.mark.parametrize("id", IDS)
def test_repeated_results_are_reproducible(client, id):
    t = get(client, id)
    a = validate(client, t)
    # Reopen the catalog with an independent Flask application/client and
    # load the exported project JSON, not the first client's in-memory data.
    fresh_client = create_app().test_client()
    original = get(fresh_client, id)
    assert original == t
    replay = {**original, "project": json.loads(json.dumps(a["project"], allow_nan=False))}
    b = validate(fresh_client, replay)
    assert_same_reference_report(a, b)
    assert get(fresh_client, id) == original

@pytest.mark.parametrize("slug,filename,func", [
    ("14-deepsense-lidar", "test_studio_deepsense.py", "analytical_dataset"),
    ("17-jrdb-human", "test_studio_jrdb.py", "synthetic_project"),
])
def test_imported_analytical_fixtures_are_not_measured_validation(client, slug, filename, func):
    from pathlib import Path
    import runpy
    fixture = runpy.run_path(str(Path(__file__).with_name(filename)))[func]()
    t = get(client, slug)
    t["project"]["dataset"] = fixture.get("dataset", fixture)
    r = validate(client, t)
    assert r["status"] == "fixture_only"
    assert not r["passed"] and r["modified"]
    assert r["reference_fingerprint"] != r["project_fingerprint"]
    assert r["run"]["result"]["evaluated"]
    assert not r["run"]["result"]["dataset_ready"]
    assert r["checks"][0]["actual"] is False
    assert any(c["passed"] for c in r["checks"][1:])
    assert r["project"]["dataset"] == t["project"]["dataset"]
    assert "dataset" not in get(client, slug)["project"]
    # Reproduce the analytical fixture without accidentally treating it as
    # the authentic measured dataset required by the original reference.
    fresh_client = create_app().test_client()
    replay = {**t, "project": json.loads(json.dumps(r["project"], allow_nan=False))}
    assert_same_reference_report(r, validate(fresh_client, replay))
    assert "dataset" not in get(fresh_client, slug)["project"]

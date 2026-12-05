"""End-to-end frozen reference catalog checks, separate from physical model tests."""
from copy import deepcopy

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
]
PREFIX = "/studio/api/templates"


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
    assert failed == EXPECTED_FAILURES.get(id, set())
    assert r["passed"] == (not failed)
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


@pytest.mark.parametrize("id", [IDS[0], IDS[4], IDS[6]])
def test_repeated_results_are_reproducible(client, id):
    t = get(client, id)
    a, b = validate(client, t), validate(client, t)
    assert a["checks"] == b["checks"]
    assert a["run"]["result"] == b["run"]["result"]
    assert a["run"].get("artifacts") == b["run"].get("artifacts")

"""Specialized model graph contracts: explicit data/geometry, no hidden replay."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

pytest.importorskip("flask")

from app.studio import run_project, _json_safe
from app.studio_templates import get_template, get_legacy_template
from app.studio_template_migration import reference_result
from app.validators import ValidationError


def _run(template):
    graph = run_project({**template["project"], "action": "graph-run"})
    return reference_result(graph, template["action"], template["result_node_id"])


def test_wired_channel_coordinates_affect_real_geometry_not_frozen_formula():
    t = get_template("12-nazar-channel")
    t["project"]["nodes"] = deepcopy(t["project"]["nodes"])
    ue = next(n for n in t["project"]["nodes"] if n["name"] == "UE1")
    ue["x"], ue["y"] = 6, 8
    result = _run(t)["result"]
    assert result["ue1_ris_distance_m"] == pytest.approx(10)
    assert result["ue1_ris_pathloss_db"] == pytest.approx(52)
    # Frozen published audit is not silently re-targeted at edited coordinates.
    assert not result["all_checks_pass"]


def test_channel_scene_does_not_discover_unwired_users_silently():
    t = get_template("12-nazar-channel")
    t["project"]["edges"] = [e for e in t["project"]["edges"]
                             if not (e["source"] == "UE1" and e["target"] == "SCENE1")]
    with pytest.raises(ValidationError, match="five connected users"):
        _run(t)


@pytest.mark.parametrize("slug,filename,func", [
    ("14-deepsense-lidar", "test_studio_deepsense.py", "analytical_dataset"),
    ("17-jrdb-human", "test_studio_jrdb.py", "synthetic_project"),
])
def test_imported_analytical_data_results_identical_and_never_measured_ready(slug, filename, func):
    data = runpy.run_path(str(Path(__file__).with_name(filename)))[func]()
    dataset = data.get("dataset", data)
    t, legacy = get_template(slug), get_legacy_template(slug)
    t["project"]["dataset"] = deepcopy(dataset)
    expected = _json_safe(run_project({**legacy["project"], "dataset": dataset, "action": legacy["action"]}))
    actual = _run(t)
    assert actual == expected
    assert actual["result"]["evaluated"] is True
    assert actual["result"]["dataset_ready"] is False
    assert t["project"]["dataset"] == dataset


def test_distillation_consumes_temporal_dataset_artifact_not_other_research_data():
    t = get_template("15-zakeri-kd")
    source = next(n for n in t["project"]["nodes"] if n["type"] == "research-dataset")
    source["params"]["mode"] = "deepsense"
    with pytest.raises(ValidationError, match="chronological temporal-beam"):
        _run(t)


def test_distillation_consumes_imported_chronological_fixture():
    module = runpy.run_path(str(Path(__file__).with_name("test_studio_zakeri2026.py")))
    dataset = module["_fixture"]()
    settings = module["_FAST"]
    t, legacy = get_template("15-zakeri-kd"), get_legacy_template("15-zakeri-kd")
    t["project"]["dataset"] = deepcopy(dataset)
    t["project"]["settings"].update(settings)
    model = next(n for n in t["project"]["nodes"] if n["type"] == "beam-ranking-model")
    model["params"].update(settings)
    legacy["project"]["settings"].update(settings)
    expected = _json_safe(run_project({**legacy["project"], "dataset": dataset, "action": legacy["action"]}))
    actual = _run(t)
    assert actual == expected
    assert actual["result"]["test_windows"] == 3
    assert actual["dataset_provenance"]["measurement_claim"] is False

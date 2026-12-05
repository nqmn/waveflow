"""Numerical and execution parity of all migrated editable reference graphs."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("flask")
from app.studio import run_project
from app.studio_templates import get_template, get_legacy_template, list_templates, validate_template
from app.studio_template_migration import reference_result
from app.validators import ValidationError

_audit_spec = importlib.util.spec_from_file_location(
    "studio_migration_audit", Path(__file__).resolve().parents[1] / "tools/studio_migration_audit.py")
audit = importlib.util.module_from_spec(_audit_spec)
_audit_spec.loader.exec_module(audit)

IDS = [t["id"] for t in list_templates()]


@pytest.mark.parametrize("slug", IDS)
def test_migrated_graph_numeric_parity_with_legacy(slug):
    template = get_template(slug)
    legacy = get_legacy_template(slug)
    assert template["checks"] == legacy["checks"]
    assert template["project"] != legacy["project"]
    assert template["graph_migrated"]
    before = deepcopy(template["project"])
    comparison = audit.compare_template(slug)
    assert comparison["parity"], comparison
    assert before == template["project"]
    assert get_template(slug)["project"] == before


def test_validation_dispatches_only_the_graph(monkeypatch):
    template = get_template("01-single-ris")
    calls = []

    def graph_only(project):
        calls.append(project["action"])
        assert project["action"] == "graph-run"
        return run_project(project)

    report = validate_template({"template_id": template["id"], "project": template["project"]}, graph_only)
    assert report["passed"]
    assert calls == ["graph-run"]
    assert report["graph_run"]["action"] == "graph-run"
    assert reference_result(report["graph_run"], template["action"], template["result_node_id"]) == report["run"]


def test_disconnected_result_component_cannot_validate():
    template = get_template("01-single-ris")
    project = deepcopy(template["project"])
    result_id = template["result_node_id"]
    project["edges"] = [e for e in project["edges"] if e["target"] != result_id]
    with pytest.raises(ValidationError):
        validate_template({"template_id": template["id"], "project": project}, run_project)


def test_removed_result_is_not_silently_replaced_by_legacy_action():
    template = get_template("01-single-ris")
    project = deepcopy(template["project"])
    ident = template["result_node_id"]
    project["nodes"] = [n for n in project["nodes"] if n["id"] != ident]
    project["edges"] = [e for e in project["edges"] if ident not in (e["source"], e["target"])]
    with pytest.raises(ValidationError, match="research result component"):
        validate_template({"template_id": template["id"], "project": project}, run_project)

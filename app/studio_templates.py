"""Read-only reference catalog and independent, frozen-result comparisons."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import json
import math

from app.validators import ValidationError

_DIRECTORY = Path(__file__).with_name("reference_templates")
_MANIFEST = (
    "01-single-ris", "02-phase-quantization", "03-multi-ris-selection",
    "04-cooperative-multi-ris", "05-lidar-human", "06-dynamic-tracking",
    "07-ml-beamforming", "08-simris-published", "09-johari-2025",
    "10-liu-2024", "11-vordonis-2025",
    "12-nazar-channel", "13-nazar-gnn", "14-deepsense-lidar",
    "15-zakeri-kd", "16-sigma-isac", "17-jrdb-human",
    "18-csi-basic", "19-csi-mobility", "20-csi-multi-ris",
    "21-csi-lidar", "22-csi-predictive-beam",
)
_SCHEMA = 1


def get_legacy_template(template_id):
    if not isinstance(template_id, str) or template_id not in _MANIFEST:
        raise ValidationError("Unknown reference template")
    # Only packaged, explicitly allowlisted paths; no client-controlled filesystem paths.
    with (_DIRECTORY / (template_id + ".json")).open(encoding="utf-8") as fp:
        template = json.load(fp)
    return template


def get_template(template_id):
    """Return the migrated editable copy; original manifest stays immutable."""
    from app.studio_template_migration import migrate_project
    template = get_legacy_template(template_id)
    project, result_id = migrate_project(template["project"], template["action"])
    return {**template, "project": project, "graph_migrated": True,
            "result_node_id": result_id}


def list_templates():
    return [
        {**{key: value for key, value in get_legacy_template(template_id).items()
            if key not in ("project", "checks")}, "graph_migrated": True}
        for template_id in _MANIFEST
    ]


def _canonical(project):
    """Compare execution-relevant configuration, not canvas layout or edge IDs."""
    from app.studio import _project
    nodes, edges, settings, selection = _project(project)
    node_list = sorted(nodes, key=lambda n: n["id"])
    edge_list = sorted(
        [{k: e.get(k) for k in ("source", "target", "sourceHandle", "targetHandle")}
         for e in edges],
        key=lambda e: tuple(str(e[k]) for k in ("source", "target", "sourceHandle", "targetHandle")),
    )
    canonical = {"nodes": node_list, "edges": edge_list, "settings": settings, "selection": selection}
    for key in ("dataset", "datasets", "predictor_model", "predictor_models"):
        if project.get(key) is not None:
            canonical[key] = project[key]
    return canonical


def _fingerprint(project):
    data = json.dumps(_canonical(project), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode("utf-8")).hexdigest()


def _lookup(run, path):
    value = run
    for part in path.split("."):
        try:
            value = value[int(part)] if isinstance(value, (list, tuple)) else value[part]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    return value


def _check(run, reference):
    actual = _lookup(run, reference["path"])
    expected = reference["expected"]
    tolerance = reference.get("tolerance", 0)
    operator = reference.get("operator", "eq")
    if isinstance(expected, bool):
        passed = isinstance(actual, (bool,)) and actual == expected
    elif isinstance(expected, (float, int)):
        try:
            if isinstance(actual, bool):
                raise ValueError("bool is not a numeric result")
            actual = float(actual)
            if not math.isfinite(actual):
                raise ValueError("nonfinite result")
            if operator == "min":
                passed = actual >= expected - tolerance
            elif operator == "max":
                passed = actual <= expected + tolerance
            else:
                passed = abs(actual - expected) <= tolerance
        except (TypeError, ValueError):
            passed = False
            actual = None
    else:
        passed = actual == expected
    return {**reference, "actual": actual, "passed": bool(passed)}


def validate_template(data, run_project):
    template = get_template(data.get("template_id"))
    project = data.get("project")
    if not isinstance(project, dict):
        raise ValidationError("Provide the complete current project snapshot")
    reference_hash = _fingerprint(template["project"])
    project_hash = _fingerprint(project)
    modified = reference_hash != project_hash
    # Templates contain only paths and expected values. No client-supplied
    # reference, arbitrary formula evaluation, or filesystem write is allowed.
    from app.studio_template_migration import reference_result
    graph_run = run_project({**deepcopy(project), "action": "graph-run"})
    run = reference_result(graph_run, template["action"], template["result_node_id"])
    data_required = bool(template.get("dataset_required") and not run.get("result", {}).get("dataset_ready", False))
    fixture_only = data_required and bool(run.get("result", {}).get("evaluated"))
    checks = ([{**c, "actual": None, "passed": False, "status": "not_run"} for c in template["checks"]]
              if data_required and not fixture_only else [_check(run, c) for c in template["checks"]])
    passed = bool(not data_required and checks and all(row["passed"] for row in checks))
    status = "fixture_only" if fixture_only else "data_required" if data_required else "pass" if passed else "fail"
    warnings = list(run.get("warnings", []))
    if modified:
        warnings.insert(0, "Project differs from the default migrated reference. Results are still compared with the original frozen targets; reload the template to validate the baseline.")
    return {
        "schema": _SCHEMA,
        "template_id": template["id"],
        "title": template["title"],
        "template_version": template["template_version"],
        "modified": modified,
        "passed": passed,
        "status": status,
        "checks": checks,
        "run": run,
        "graph_run": graph_run,
        "warnings": warnings,
        "project": deepcopy(project),
        "reference_fingerprint": reference_hash,
        "project_fingerprint": project_hash,
        "source": template["source"],
        "source_url": template.get("source_url", ""),
        "limitations": template["limitations"],
    }

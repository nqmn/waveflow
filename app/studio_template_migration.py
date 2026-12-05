"""Migrate immutable reference fixtures to editable component projects.

The original JSON manifests (including their reference calculations, geometry
and expected checks) are retained verbatim as the pre-migration benchmark.
Only the editable copy is migrated. Runtime execution is governed by typed graph
ports, not by a template ID or an implicit reference-action dispatch.
"""
from copy import deepcopy

from app.validators import ValidationError


def migrate_project(project, action):
    """Return a fresh editable project and the ID of its numerical result block."""
    if action in {"single-beam", "phase-compare", "multi-select", "cooperative",
                  "simris-reference", "paper", "liu2024", "vordonis2025"}:
        from app.studio_graph_research_rf import migrate
    elif action in {"lidar", "tracking", "ml-beam", "sigma-isac"}:
        from app.studio_graph_research_sensing import migrate
    elif action in {"nazar-channel", "nazar-gnn", "deepsense", "zakeri-kd", "jrdb-human"}:
        from app.studio_graph_research_ml import migrate
    elif action == "csi-forecast":
        from app.studio_graph_research_csi import migrate
    else:
        raise ValidationError("Unknown reference component migration")
    editable, result_id = migrate(deepcopy(project), action)
    if not isinstance(result_id, str) or result_id not in {n["id"] for n in editable["nodes"]}:
        raise RuntimeError("Invalid migrated result component")
    return editable, result_id


def reference_result(graph_run, action, preferred_id=None):
    """Read the actual graph artifact, never execute a second research action."""
    matches = []
    for node in graph_run.get("graph", {}).get("nodes", []):
        for artifact in node.get("outputs", {}).values():
            if artifact.get("kind") == "research-result":
                value = artifact.get("value")
                if (isinstance(value, dict) and value.get("action") == action
                        and isinstance(value.get("result"), dict)):
                    if node["id"] == preferred_id:
                        return value
                    matches.append(value)
    if len(matches) != 1:
        raise ValidationError(
            "Validation needs one connected research result component for this reference method. "
            "Reload the migrated template or restore the appropriate result component."
        )
    return matches[0]

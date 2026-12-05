"""Compare all migrated reference calculations with the original numerical path.

Run from repo root: PYTHONPATH=. python tools/studio_migration_audit.py
Optional --baseline points to a pre-migration capture with status/checks/result
per template. This is an offline audit, not a Studio server file reader.
"""
import argparse
from contextlib import redirect_stdout
import json
import math
from pathlib import Path
import sys

from app.studio import run_project, _json_safe
from app.studio_templates import get_legacy_template, get_template, list_templates, validate_template, _check

# Actual wall-clock performance is not a numerical prediction or physics result.
VOLATILE = {"training_ms", "inference_ms", "inference_latency_ms_per_row"}
REL_TOL = 1e-9
ABS_TOL = 1e-12


def old_evidence(template):
    legacy = get_legacy_template(template["id"])
    run = _json_safe(run_project({**legacy["project"], "action": legacy["action"]}))
    result = run["result"]
    missing = bool(legacy.get("dataset_required") and not result.get("dataset_ready", False))
    fixture = missing and bool(result.get("evaluated"))
    checks = ([{**c, "actual": None, "passed": False, "status": "not_run"} for c in legacy["checks"]]
              if missing and not fixture else [_check(run, c) for c in legacy["checks"]])
    status = "fixture_only" if fixture else "data_required" if missing else (
        "pass" if checks and all(c["passed"] for c in checks) else "fail")
    return {"status": status, "checks": checks, "result": result}


def compare_values(before, after):
    """Compare every baseline leaf recursively; report additional new fields separately."""
    report = {"numeric_count": 0, "other_count": 0, "max_abs_delta": 0.0,
              "max_relative_delta": 0.0, "differences": [], "extra_fields": [], "excluded": []}

    def walk(a, b, path):
        path_text = ".".join(path)
        if path and path[-1] in VOLATILE:
            report["excluded"].append(path_text)
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for key, value in a.items():
                if key not in b:
                    report["differences"].append({"path": ".".join(path + [key]), "reason": "missing"})
                else:
                    walk(value, b[key], path + [key])
            report["extra_fields"].extend(".".join(path + [k]) for k in b.keys() - a.keys())
        elif isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                report["differences"].append({"path": path_text, "reason": "list length differs"})
            else:
                for i, (x, y) in enumerate(zip(a, b)):
                    walk(x, y, path + [str(i)])
        elif (isinstance(a, (int, float)) and not isinstance(a, bool) and
              isinstance(b, (int, float)) and not isinstance(b, bool)):
            report["numeric_count"] += 1
            delta = abs(a - b)
            report["max_abs_delta"] = max(report["max_abs_delta"], delta)
            if max(abs(a), abs(b)) > 0:
                report["max_relative_delta"] = max(report["max_relative_delta"],
                                                    delta / max(abs(a), abs(b)))
            if not math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL):
                report["differences"].append({"path": path_text, "before": a, "after": b})
        else:
            report["other_count"] += 1
            if type(a) != type(b) or a != b:
                report["differences"].append({"path": path_text, "before": a, "after": b})
    walk(before, after, [])
    return report


def compare_template(template_id, before=None):
    template = get_template(template_id)
    if before is None:
        before = old_evidence(template)
    after = _json_safe(validate_template({"template_id": template_id, "project": template["project"]},
                                         run_project))
    checks = []
    for a, b in zip(before["checks"], after["checks"]):
        comparison = compare_values(a, b)
        checks.append({"path": a["path"], "expected": a["expected"],
                       "tolerance": a.get("tolerance", 0), "operator": a.get("operator", "eq"),
                       "actual_before": a["actual"], "actual_after": b["actual"],
                       "passed_before": a["passed"], "passed_after": b["passed"],
                       "status_before": a.get("status", "run"), "status_after": b.get("status", "run"),
                       "equal": not comparison["differences"]})
    results = compare_values(before["result"], after["run"]["result"])
    return {"id": template_id, "action": template["action"],
            "status_before": before["status"], "status_after": after["status"],
            "modified": after["modified"],
            "nodes": len(template["project"]["nodes"]), "edges": len(template["project"]["edges"]),
            "execution_order": after["graph_run"]["graph"]["order"],
            "result_node": template["result_node_id"],
            "checks_total_before": len(before["checks"]), "checks_total_after": len(after["checks"]),
            "checks": checks, "results": results,
            "parity": (before["status"] == after["status"] and not after["modified"] and
                       len(before["checks"]) == len(after["checks"]) and all(c["equal"] for c in checks)
                       and not results["differences"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--baseline-revision", default="legacy calculation path (current checkout)")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    frozen = json.loads(args.baseline.read_text()) if args.baseline else None
    result = {"schema": "waveflow-template-migration-parity-v1",
              "baseline_revision": args.baseline_revision, "relative_tolerance": REL_TOL,
              "absolute_tolerance": ABS_TOL, "excluded_wall_clock_fields": sorted(VOLATILE),
              "templates": []}
    for item in list_templates():
        slug = item["id"]
        with redirect_stdout(sys.stderr):
            comparison = compare_template(slug, None if frozen is None else frozen[slug])
        result["templates"].append(comparison)
        print(slug, "PARITY" if comparison["parity"] else "DIFF",
              comparison["status_before"], "→", comparison["status_after"],
              comparison["results"]["numeric_count"], "numeric leaves", flush=True)
        for difference in comparison["results"]["differences"][:10]:
            print("  ", difference)
    result["all_parity"] = all(t["parity"] for t in result["templates"])
    if args.output:
        args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    return 0 if result["all_parity"] else 1


if __name__ == "__main__":
    sys.exit(main())

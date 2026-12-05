"""Authenticated browser component-migrated reference regression and screenshots.

Run after installing Playwright and Chromium: python tools/studio_reference_smoke.py
Add --screenshots to refresh the guide's images.
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    parser.add_argument("--start", type=int, default=1, help="Only refresh screenshots at/after this template number")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server
    from studio_browser_auth import create_smoke_app, browser_sign_in
    from app.studio_templates import list_templates, get_template

    out = Path(__file__).resolve().parents[1] / "docs/studio/references"
    server = make_server("127.0.0.1", 0, create_smoke_app())
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw, TemporaryDirectory() as temp:
            browser = pw.chromium.launch(
                executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"],
            )
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            browser_sign_in(page, f"http://127.0.0.1:{server.server_port}/studio/")
            page.locator(".react-flow__node").first.wait_for()

            def shot(name):
                if args.screenshots and (name=="00-library" or int(name[:2])>=args.start):
                    out.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(200)
                    page.screenshot(path=str(out / (name + ".jpg")), type="jpeg", quality=72)

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            for i, summary in enumerate(list_templates()):
                t = get_template(summary["id"])
                assert t.get("graph_migrated") and t.get("result_node_id"), t["id"]
                button("Reference templates", page.locator(".menubar")).click()
                dialog = page.get_by_role("dialog", name="Reference templates")
                dialog.locator(".reference-option").filter(has_text=t["title"]).click()
                dialog.locator(".reference-detail h2").get_by_text(t["title"], exact=True).wait_for()
                if i == 0:
                    shot("00-library")
                button("Load template", dialog).click()
                button("Schematic", page.locator(".workspace-tabs")).click()
                page.wait_for_function("(count) => document.querySelectorAll('.react-flow__node').length === count", arg=len(t["project"]["nodes"]))
                shot(t["id"] + "-schematic")
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and r.request.method == "POST", timeout=120000) as event:
                    button("Run simulation").click()
                r = event.value
                simulation = r.json()
                assert r.ok and simulation["action"] == "graph-run", simulation
                assert r.request.post_data_json["action"] == "graph-run"
                assert simulation["result"]["executed_nodes"] == len(t["project"]["nodes"])
                analysis = next(node for node in simulation["graph"]["nodes"] if node["id"] == t["result_node_id"])
                artifact = analysis["outputs"]["sensor-out"]
                assert artifact["kind"] == "research-result" and artifact["value"]["action"] == t["action"]
                # Run simulation presents the result envelope emitted by the graph.
                page.locator(".research-view").get_by_role("heading", name=t["title"], exact=True).wait_for()
                button("Graph results", page.locator(".workspace-tabs")).click()
                page.locator(f'.graph-node[data-node-id="{t["result_node_id"]}"]').wait_for()
                assert page.locator(".graph-node").count() == len(t["project"]["nodes"])
                button("Research results", page.locator(".workspace-tabs")).click()
                with page.expect_response(lambda r: r.url.endswith("/studio/api/templates/validate") and r.request.method == "POST", timeout=120000) as event:
                    button("Validate results").click()
                r = event.value
                result = r.json()
                assert r.ok, result
                assert not result["modified"], result
                assert result["run"]["action"] == t["action"]
                graph = result["graph_run"]
                assert graph["action"] == "graph-run"
                assert graph["result"]["graph_sha256"] == simulation["result"]["graph_sha256"]
                assert graph["result"]["executed_nodes"] == len(t["project"]["nodes"])
                analyzed = next(node for node in graph["graph"]["nodes"] if node["id"] == t["result_node_id"])
                assert analyzed["outputs"]["sensor-out"]["value"] == result["run"]
                status = "data_required" if i in (13,16) else "fail" if i in (8,10) else "pass"
                assert result["status"] == status, result["checks"]
                passed = status == "pass"
                assert result["passed"] == passed
                label = "DATA REQUIRED" if status=="data_required" else status.upper()
                page.locator(".validation-section").wait_for()
                page.locator(".research-actions .reference-badge").get_by_text(label, exact=True).wait_for()
                page.locator(".research-view").evaluate("(el)=>el.scrollTop=0")
                shot(t["id"] + "-validation")
                if i in (0, 3, 4, 5, 6, 9, 10, 11, 12, 14, 15, 17, 18, 19, 20, 21):
                    plot = page.locator(".research-view").get_by_text("RIS phase matrix", exact=True)
                    chart = page.locator(".research-view svg").filter(has=page.locator("line"))
                    if chart.count():
                        chart.first.scroll_into_view_if_needed()
                        shot(t["id"] + "-plot")
                    elif plot.count():
                        plot.scroll_into_view_if_needed()
                        shot(t["id"] + "-phase")
                if i == 4:
                    with page.expect_download() as event:
                        button("Model & dataset artifacts").click()
                    path = Path(temp) / "lidar-artifacts.json"
                    event.value.save_as(str(path))
                    assert json.loads(path.read_text())
                if i in (8,10):
                    with page.expect_download() as event:
                        button("Evidence JSON").click()
                    path = Path(temp) / (t["id"] + ".json")
                    event.value.save_as(str(path))
                    bundle = json.loads(path.read_text())
                    assert bundle["report"]["passed"] is False
                if i in (13,16):
                    import runpy
                    fixture_file, func = ("test_studio_deepsense.py","analytical_dataset") if i==13 else ("test_studio_jrdb.py","synthetic_project")
                    fixture = runpy.run_path(str(out.parents[2] / "tests" / fixture_file))[func]()
                    dataset = fixture.get("dataset",fixture)
                    fixture_path = Path(temp)/f"{t['id']}-fixture.json"
                    fixture_path.write_text(json.dumps(dataset))
                    page.get_by_label("Dataset JSON file").set_input_files(str(fixture_path))
                    button("Replace dataset").wait_for()
                    with page.expect_response(lambda r:r.url.endswith("/studio/api/templates/validate") and r.request.method=="POST",timeout=120000) as event:
                        button("Validate results").click()
                    report = event.value.json()
                    assert report["status"]=="fixture_only" and report["run"]["result"]["evaluated"],report
                    page.locator(".research-actions .reference-badge").get_by_text("FIXTURE ONLY",exact=True).wait_for()
                    page.locator(".research-view").evaluate("(el)=>el.scrollTop=0")
                    shot(t["id"]+"-fixture")
                    with page.expect_download() as event:
                        button("Save project",page.locator(".menubar")).click()
                    path = Path(temp)/f"{t['id']}-project.json"
                    event.value.save_as(str(path))
                    assert json.loads(path.read_text())["dataset"]==dataset
                    page.locator(".menubar input[type=file]").set_input_files(str(path))
                    button("Replace dataset").wait_for()
                    assert page.locator(".reference-context").get_by_text(t["title"],exact=True).count()==1
                print("PASS browser component graph:", t["id"], len(t["project"]["nodes"]), "nodes validation", label, flush=True)
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

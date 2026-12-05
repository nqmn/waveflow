"""Optional real-browser reference-catalog replay regression and screenshots.

Run after installing Playwright and Chromium: python tools/studio_reference_smoke.py
Add --screenshots to refresh the guide's images.
Add --via-wizard to load every template using the New Project entry point.
"""
import argparse
import json
import re
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    parser.add_argument("--start", type=int, default=1, help="Only refresh screenshots at/after this template number")
    parser.add_argument("--via-wizard", action="store_true", help="Open each reference from New Project instead of the menu shortcut")
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server
    from app import create_app
    from app.studio_templates import list_templates

    out = Path(__file__).resolve().parents[1] / "docs/studio/references"
    # Use exactly the same reproducibility contract as the API tests.
    assertions = runpy.run_path(str(out.parents[2] / "tests/test_studio_templates.py"))
    assert_same_run = assertions["assert_same_reference_run"]
    assert_same_report = assertions["assert_same_reference_report"]
    server = make_server("127.0.0.1", 0, create_app())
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
            page.goto(f"http://127.0.0.1:{server.server_port}/studio/")
            page.locator(".react-flow__node").first.wait_for()

            def shot(name):
                if args.screenshots and (name=="00-library" or int(name[:2])>=args.start):
                    out.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(200)
                    page.screenshot(path=str(out / (name + ".jpg")), type="jpeg", quality=72)

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def validate_gui():
                with page.expect_response(lambda r: r.url.endswith("/studio/api/templates/validate") and r.request.method == "POST", timeout=60000) as event:
                    button("Validate results").click()
                r = event.value
                assert r.ok, r.json()
                page.locator(".validation-section").wait_for()
                return r.json()

            def export_reopen_and_revalidate(t, original, filename):
                # Use the actual downloaded JSON, then reload a clean workspace
                # before opening the file. This prevents in-memory state from
                # making the replay appear to work when persistence is broken.
                with page.expect_download() as event:
                    button("Save project", page.locator(".menubar")).click()
                path = Path(temp) / filename
                event.value.save_as(str(path))
                exported = json.loads(path.read_text())
                assert exported == original["project"], t["id"]
                assert exported["referenceTemplateId"] == t["id"]
                page.reload()
                page.locator(".react-flow__node").first.wait_for()
                page.locator(".menubar input[type=file]").set_input_files(str(path))
                page.locator(".reference-context").get_by_text(t["title"], exact=True).wait_for()
                replay = validate_gui()
                assert_same_report(original, replay)
                return exported, replay

            for i, t in enumerate(list_templates()):
                if args.via_wizard:
                    button("New", page.locator(".menubar")).click()
                    page.get_by_role("dialog").get_by_role("button", name=re.compile("Reference templates", re.I)).click()
                else:
                    button("Reference templates", page.locator(".menubar")).click()
                dialog = page.get_by_role("dialog", name="Reference templates")
                dialog.locator(".reference-option").filter(has_text=t["title"]).click()
                dialog.locator(".reference-detail h2").get_by_text(t["title"], exact=True).wait_for()
                if i == 0:
                    shot("00-library")
                button("Load template", dialog).click()
                if i in (3, 4, 12, 15, 16, 17, 18, 19, 20, 21):
                    button("Schematic", page.locator(".workspace-tabs")).click()
                    shot(t["id"] + "-schematic")
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and r.request.method == "POST", timeout=60000) as event:
                    button("Run simulation").click()
                r = event.value
                assert r.ok and r.json()["action"] == t["action"], r.json()
                initial_run = r.json()
                page.locator(".research-view").wait_for()
                result = validate_gui()
                assert_same_run(initial_run, result["run"])
                assert not result["modified"], result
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
                export_reopen_and_revalidate(t, result, t["id"] + "-project.json")
                if i in (13,16):
                    fixture_file, func = ("test_studio_deepsense.py","analytical_dataset") if i==13 else ("test_studio_jrdb.py","synthetic_project")
                    fixture = runpy.run_path(str(out.parents[2] / "tests" / fixture_file))[func]()
                    dataset = fixture.get("dataset",fixture)
                    fixture_path = Path(temp)/f"{t['id']}-fixture.json"
                    fixture_path.write_text(json.dumps(dataset))
                    page.get_by_label("Dataset JSON file").set_input_files(str(fixture_path))
                    button("Replace dataset").wait_for()
                    report = validate_gui()
                    assert report["status"]=="fixture_only" and report["run"]["result"]["evaluated"],report
                    page.locator(".research-actions .reference-badge").get_by_text("FIXTURE ONLY",exact=True).wait_for()
                    page.locator(".research-view").evaluate("(el)=>el.scrollTop=0")
                    shot(t["id"]+"-fixture")
                    exported, replay = export_reopen_and_revalidate(t, report, f"{t['id']}-fixture-project.json")
                    assert exported["dataset"] == dataset and replay["status"] == "fixture_only"
                    button("Replace dataset").wait_for()
                    assert page.locator(".reference-context").get_by_text(t["title"],exact=True).count()==1
                print("PASS browser:", t["id"], "validation", label, "exact scientific replay after export/reopen", flush=True)
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

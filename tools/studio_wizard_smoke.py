"""Real-browser guided projects: every objective runs the actual Studio API.

Build Studio, install Playwright and Chromium, then:
    PYTHONPATH=. python tools/studio_wizard_smoke.py --screenshots
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread


OBJECTIVES = [
    ("Direct link", "Direct", "direct", None),
    ("Single RIS beamforming", "Connect", "connect", None),
    ("Multi-RIS path analysis", "Paths", "paths", None),
    ("LiDAR-assisted beamforming", "Run simulation", "lidar", "05-lidar-human"),
    ("CSI forecasting", "Generate dataset", "dataset-generate", None),
    ("Predictive RIS beamforming", "Run simulation", "csi-forecast", "22-csi-predictive-beam"),
    ("Canvas dataset + ML", "Generate dataset", "dataset-generate", None),
    ("Native dataset + ML", "Generate dataset", "dataset-generate", None),
    ("Standalone ML Predictor", "Train model", "ml-train", None),
    ("ML beamforming", "Train model", "ml-train", None),
    ("RF cascade", "Cascade", "cascade", None),
    ("OFDM analysis", "OFDM", "waveform", None),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    from app import create_app
    from playwright.sync_api import sync_playwright, expect
    from werkzeug.serving import make_server

    out = Path(__file__).resolve().parents[1] / "docs/studio/wizard"
    server = make_server("127.0.0.1", 0, create_app())
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw, TemporaryDirectory() as temp:
            browser = pw.chromium.launch(executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"])
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.server_port}/studio/")
            page.locator(".react-flow__node").first.wait_for()
            wizard = page.get_by_role("dialog", name="New project")
            menubar = page.locator(".menubar")
            ribbon = page.locator(".simulation-ribbon")
            ml = page.locator(".ml-context")

            def button(name, scope=None):
                return (scope if scope is not None else page).get_by_role("button", name=name, exact=True)

            def shot(name):
                if args.screenshots:
                    out.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(200)
                    page.screenshot(path=str(out / (name + ".jpg")), type="jpeg", quality=76)

            def new():
                button("New", menubar).click()
                expect(wizard).to_be_visible()

            def run(label, action, scope):
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and r.request.method == "POST", timeout=90000) as event:
                    button(label, scope).click()
                r = event.value
                body = r.json()
                assert r.ok and body["action"] == action and "result" in body, body
                expect(page.locator(".statusbar")).to_contain_text("Completed · " + action)
                return body

            def capture_project(filename):
                with page.expect_download() as event:
                    button("Save project", menubar).click()
                path = Path(temp) / filename
                event.value.save_as(str(path))
                return json.loads(path.read_text())

            # Cancel must leave the existing graph untouched. Ribbon must open
            # the same dialog as the menu; blank remains an explicit choice.
            initial = capture_project("initial.json")
            new()
            shot("01-new-project")
            page.keyboard.press("Escape")
            expect(wizard).not_to_be_visible()
            assert capture_project("after-cancel.json") == initial
            page.locator('.ribbon button[title="New project"]').click()
            expect(wizard).to_be_visible()
            button("Blank / Advanced Project", wizard).click()
            expect(wizard).not_to_be_visible()
            expect(page.locator(".react-flow__node")).to_have_count(0)
            assert capture_project("blank.json")["nodes"] == []
            button("Undo", menubar).click()
            expect(page.locator(".react-flow__node")).to_have_count(len(initial["nodes"]))

            new()
            button("Reference Templates", wizard).click()
            library = page.get_by_role("dialog", name="Reference templates")
            expect(library).to_be_visible()
            expect(wizard).not_to_be_visible()
            expect(library.locator(".reference-option")).to_have_count(22)
            button("Cancel", library).click()
            assert capture_project("after-library-cancel.json") == initial
            print("PASS chooser, cancel, blank, undo and reference library", flush=True)

            for objective, action_label, action, reference_id in OBJECTIVES:
                new()
                button("Guided Wizard", wizard).click()
                if objective == OBJECTIVES[0][0]:
                    shot("02-objectives")
                button(objective, wizard).click()
                # Every adaptive step must be actionable with its valid defaults.
                # Customize selected workflows as more than a preset-only check.
                for step in range(12):
                    if button("Create project", wizard).is_visible() or button("Load reference template", wizard).is_visible():
                        break
                    next_button = button("Next", wizard)
                    expect(next_button).to_be_enabled()
                    if objective == "Direct link" and wizard.get_by_label("AP1 X (m)", exact=True).is_visible():
                        wizard.get_by_label("AP1 X (m)", exact=True).fill("999")
                        expect(next_button).to_be_disabled()
                        expect(wizard.get_by_role("alert")).to_contain_text("coordinates")
                        wizard.get_by_label("AP1 X (m)", exact=True).fill("0.5")
                        wizard.get_by_label("Add wall obstruction").check()
                        wizard.get_by_label("Wall end Y (m)").fill("8")
                        wizard.get_by_label("Wall loss (dB)").fill("12")
                    if objective == "Single RIS beamforming" and wizard.get_by_label("RIS1 array side").is_visible():
                        wizard.get_by_label("RIS1 array side").fill("8")
                        wizard.get_by_label("RIS1 phase bits").fill("3")
                        wizard.get_by_label("Frequency (GHz)").fill("5.5")
                    if objective == "CSI forecasting":
                        if wizard.get_by_label("Frames per trajectory").is_visible():
                            wizard.get_by_label("Frames per trajectory").fill("48")
                            wizard.get_by_label("Trajectory count").fill("3")
                            wizard.get_by_label("History length").fill("3")
                            wizard.get_by_label("Forecast horizon").fill("3")
                            wizard.get_by_label("Frame interval (ms)").fill("90")
                            expect(next_button).to_be_disabled()
                            expect(wizard.get_by_role("alert")).to_contain_text("Doppler")
                            wizard.get_by_label("Frame interval (ms)").fill("2")
                            # Back then forward retains entered values.
                            button("Back", wizard).click()
                            button("Next", wizard).click()
                            expect(wizard.get_by_label("History length")).to_have_value("3")
                            expect(wizard.get_by_label("Frames per trajectory")).to_have_value("48")
                        shot("03-csi-step-" + str(step + 1))
                    expect(next_button).to_be_enabled()
                    next_button.click()
                else:
                    raise AssertionError(f"Wizard did not reach review: {objective}")
                if objective == "CSI forecasting":
                    wizard.get_by_label("Project name").fill("Wizard CSI test")
                    shot("04-csi-review")
                finish = "Load reference template" if reference_id else "Create project"
                button(finish, wizard).click()
                expect(wizard).not_to_be_visible(timeout=30000)
                project = capture_project(f"guided-{action}-{objective}.json")
                assert project["version"] == 1 and project["nodes"] and project["edges"], project
                expect(page.locator(".react-flow__node")).to_have_count(len(project["nodes"]))
                if reference_id:
                    assert project["referenceTemplateId"] == reference_id, project
                    body = run(action_label, action, page.locator(".reference-context").first)
                    with page.expect_response(lambda r: r.url.endswith("/studio/api/templates/validate") and r.request.method == "POST", timeout=90000) as event:
                        button("Validate results").click()
                    assert event.value.ok and event.value.json()["status"] == "pass", event.value.json()
                else:
                    assert not project.get("referenceTemplateId")
                    body = run(action_label, action, ml if action.startswith("ml-") or action == "dataset-generate" else ribbon)
                    if objective == "Direct link":
                        assert project["nodes"][0]["x"] == .5 and any(n["type"] == "wall" for n in project["nodes"])
                        assert body["result"]["line_of_sight"] is False
                    if objective == "Single RIS beamforming":
                        ris = next(n for n in project["nodes"] if n["type"] == "ris")
                        assert ris["params"]["arraySize"] == 8 and ris["params"]["bits"] == 3
                        assert all(n["params"]["freqGHz"] == 5.5 for n in project["nodes"] if n["type"] in ("ap", "ris"))
                        assert body["phases"]["bits"] == 3 and body["phases"]["grid_size"] == 8
                    if action == "dataset-generate":
                        assert len(body["dataset"]["rows"]) >= 8
                        if objective == "CSI forecasting":
                            assert project["name"] == "Wizard CSI test"
                            assert len(body["raw_dataset"]["rows"]) == 144
                            assert len(body["dataset"]["rows"]) == 129
                            assert "lag2_ris1_re" in body["dataset"]["columns"] and "lag3_ris1_re" not in body["dataset"]["columns"]
                        button("Use suggested features").click()
                        trained = run("Train model", "ml-train", ml)
                        assert trained["artifacts"]["model"]
                        if objective == "CSI forecasting":
                            assert trained["result"]["split_strategy"].startswith("csi-") and trained["result"]["nmse"] >= 0
                            shot("06-csi-trained")
                    if objective == "ML beamforming":
                        button("Use trained model").click()
                        run("Run prediction", "ml-predict", ml)
                        run("Evaluate ML beam", "ml-beam-evaluate", ml)
                if objective == "CSI forecasting":
                    button("Schematic", page.locator(".workspace-tabs")).click()
                    shot("05-csi-generated-canvas")
                print("PASS wizard:", objective, "→", action, flush=True)
            assert not errors, errors
            browser.close()
            print("PASS all 12 guided objectives against the native Studio API", flush=True)
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

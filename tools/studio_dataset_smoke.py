"""Real-browser test and screenshot capture for native Dataset Generator + ML.

After building Studio and installing Playwright, run:
    python tools/studio_dataset_smoke.py --screenshots
"""
import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    from app import create_app
    from playwright.sync_api import sync_playwright, expect
    from werkzeug.serving import make_server

    out = Path(__file__).resolve().parents[1] / "docs/studio/dataset"
    server = make_server("127.0.0.1", 0, create_app())
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw, TemporaryDirectory() as temp:
            browser = pw.chromium.launch(executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"])
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}/studio/")
            page.locator(".react-flow__node").first.wait_for()
            p = Path(temp)

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def shot(name):
                if args.screenshots:
                    out.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(250)
                    page.screenshot(path=str(out / (name + ".jpg")), type="jpeg", quality=76)
                print("PASS", name, flush=True)

            def preset(name):
                page.get_by_label("Reference preset").select_option(name)
                page.locator(".ml-context").wait_for()
                expect(page.locator(".react-flow__node")).to_have_count(4)
                expect(page.locator(".react-flow__edge")).to_have_count(3)

            def run(label, action):
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and r.request.method == "POST",
                                          timeout=60000) as pending:
                    button(label, page.locator(".ml-context")).click()
                r = pending.value
                body = r.json()
                assert r.ok and body["action"] == action, body
                page.locator(".statusbar").get_by_text("Completed · " + action, exact=False).wait_for()
                return body

            def save(label, filename, scope=None):
                with page.expect_download() as pending:
                    button(label, scope).click()
                dest = p / filename
                pending.value.save_as(str(dest))
                return dest

            preset("dataset-generator")
            page.locator(".react-flow__node").filter(has_text="Dataset Generator").click()
            expect(page.get_by_label("Builder mode")).to_have_value("ris-aware")
            shot("01-generator-schematic")

            generated = run("Generate dataset", "dataset-generate")["dataset"]
            assert generated["schema"] == "waveflow-ml-v1"
            assert generated["source_kind"] == "generated-rf"
            assert len(generated["rows"]) == 100 and len(generated["columns"]) == 31
            page.locator(".ml-summary").get_by_text("100 rows", exact=False).wait_for()
            shot("02-dataset-viewer")
            initial_json = save("Export dataset JSON", "generated.json")
            original_csv = save("Export dataset CSV", "generated.csv")
            assert json.loads(initial_json.read_text()) == generated
            with original_csv.open(newline="") as f:
                records = list(csv.reader(f))
            assert records[0] == generated["columns"]
            assert [[float(v) for v in row] for row in records[1:]] == generated["rows"]

            # Verify one page of rows and the histogram, then train on native suggested inputs.
            page.locator(".dataset-stats").scroll_into_view_if_needed()
            expect(page.get_by_role("img", name="best_angle distribution")).to_be_visible()
            button("Next dataset page").click()
            expect(page.get_by_text("Rows 26–50 of 100", exact=False)).to_be_visible()
            shot("06-dataset-distribution")
            button("Use suggested features").click()
            # Train directly from the generated source, no user file conversion.
            trained = run("Train model", "ml-train")
            assert trained["result"]["train_rows"] + trained["result"]["test_rows"] == len(generated["rows"])
            assert trained["result"]["duplicate_feature_overlap"] == 0
            assert trained["artifacts"]["model"]["targets"] == ["best_angle"]
            assert trained["artifacts"]["model"]["features"] == generated["provenance"]["suggested_features"]
            page.locator(".research-view").wait_for()
            shot("03-training-results")
            button("Use trained model").click()
            button("Run prediction", page.locator(".ml-context")).wait_for()
            model_json = save("Export attached model", "model.json", page.locator(".ml-context"))

            # Change only generator seed, then predict using the frozen model.
            button("Schematic", page.locator(".workspace-tabs")).click()
            page.locator(".react-flow__node").filter(has_text="Dataset Generator").click()
            page.locator("#prop-seed").fill("43")
            page.locator("#prop-seed").press("Tab")
            fresh = run("Generate dataset", "dataset-generate")["dataset"]
            assert len(fresh["rows"]) == 100
            assert fresh["provenance"]["fingerprint"] != generated["provenance"]["fingerprint"]
            assert fresh["provenance"]["parameters"]["seed"] == 43
            fresh_csv = save("Export dataset CSV", "fresh.csv")
            fresh_json = save("Export dataset JSON", "fresh.json")
            inferred = run("Run prediction", "ml-predict")
            assert inferred["result"]["train_rows"] == 0
            assert inferred["result"]["predicted_rows"] == 100
            assert inferred["artifacts"]["model"] == trained["artifacts"]["model"]
            assert inferred["result"]["model_sha256"] == trained["result"]["model_sha256"]
            assert inferred["result"]["model_bytes"] == trained["result"]["model_bytes"]
            shot("04-frozen-inference")

            # Save/open the project and verify full dataset provenance + frozen model.
            saved_project = save("Save project", "project.json", page.locator(".menubar"))
            project_data = json.loads(saved_project.read_text())
            assert project_data["dataset"] == fresh
            assert project_data["predictor_model"] == trained["artifacts"]["model"]
            button("New", page.locator(".menubar")).click()
            page.get_by_role("dialog", name="New project").get_by_role("button", name="Blank / Advanced Project", exact=True).click()
            page.locator(".menubar input[type=file]").set_input_files(str(saved_project))
            button("Run prediction", page.locator(".ml-context")).wait_for()
            assert run("Run prediction", "ml-predict")["rows"] == inferred["rows"]

            # New, independent generic ML project: import the CSV produced by the
            # generator, import the frozen model, and reproduce the numeric rows.
            preset("ml-predictor")
            page.get_by_label("ML CSV file").set_input_files(str(fresh_csv))
            page.locator(".ml-summary").get_by_text("100 rows", exact=False).wait_for()
            page.get_by_label("Predictor model JSON file").set_input_files(str(model_json))
            page.locator(".ml-summary").get_by_text("Frozen", exact=False).wait_for()
            replay = run("Run prediction", "ml-predict")
            assert replay["rows"] == inferred["rows"]
            assert replay["result"]["model_sha256"] == trained["result"]["model_sha256"]
            shot("05-csv-reloaded")
            # A data-only JSON import preserves seed/physics/fingerprint.
            page.get_by_label("ML dataset JSON file").set_input_files(str(fresh_json))
            page.locator(".ml-summary").get_by_text("Generated RF simulation", exact=False).wait_for()
            assert run("Run prediction", "ml-predict")["rows"] == inferred["rows"]

            # Retrain directly from the exported CSV in the generic source graph.
            button("Detach model", page.locator(".ml-context")).click()
            page.get_by_label("ML CSV file").set_input_files(str(original_csv))
            page.locator(".ml-summary").get_by_text("Local dataset", exact=False).wait_for()
            button("View dataset", page.locator(".ml-context")).click()
            button("Use suggested features").click()
            retrained = run("Train model", "ml-train")
            assert retrained["result"]["train_rows"] + retrained["result"]["test_rows"] == 100
            assert retrained["artifacts"]["model"] == trained["artifacts"]["model"]
            assert retrained["rows"] == trained["rows"]

            # All other generation modes execute from the same GUI component.
            for mode, columns in (("stratified", 31), ("static", 33), ("simris", 34)):
                preset("dataset-generator")
                page.locator(".react-flow__node").filter(has_text="Dataset Generator").click()
                page.get_by_label("Builder mode").select_option(mode)
                page.get_by_label("Samples").fill("16")
                page.get_by_label("Samples").press("Tab")
                table = run("Generate dataset", "dataset-generate")["dataset"]
                assert table["provenance"]["mode"] == mode
                assert len(table["columns"]) == columns and len(table["rows"]) == 16
                button("Use suggested features").click()
                mode_model = run("Train model", "ml-train")
                assert mode_model["result"]["train_rows"] == 12
                assert mode_model["artifacts"]["model"]["features"] == table["provenance"]["suggested_features"]
                print("PASS", mode, "generation + training", flush=True)

            # Same API from the lower Studio command interpreter.
            preset("dataset-generator")
            button("Terminal", page.locator(".dock-tabs")).click()
            cli = page.get_by_label("WaveFlow CLI command")
            cli.fill("dataset-generate")
            with page.expect_response(lambda r: r.url.endswith("/studio/api/cli")) as pending:
                cli.press("Enter")
            assert pending.value.ok, pending.value.json()
            page.locator(".ml-summary").get_by_text("100 rows", exact=False).wait_for()
            assert pending.value.json()["dataset"] == generated
            assert not errors, errors
            print("PASS all native modes, dataset/CSV/project export/reload, CLI and ML inference", flush=True)
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

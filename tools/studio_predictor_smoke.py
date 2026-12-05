"""Real-browser smoke for standalone ML and the wired native RF bridge.

Run after installing the web extra, building Studio, and installing Playwright:
    python tools/studio_predictor_smoke.py --screenshots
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
    args = parser.parse_args()
    from app import create_app
    from playwright.sync_api import sync_playwright, expect
    from werkzeug.serving import make_server
    out = Path(__file__).resolve().parents[1] / "docs/studio/ml"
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

            def select_preset(name):
                page.get_by_label("Reference preset").select_option(name)
                page.locator(".ml-context").wait_for()

            def run(label, action):
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and r.request.method=="POST",
                                          timeout=60000) as response:
                    button(label).click()
                r = response.value
                body = r.json()
                assert r.ok and body["action"] == action, body
                page.locator(".statusbar").get_by_text("Completed · " + action).wait_for()
                page.locator(".research-view").wait_for()
                return body

            # Train on reproducible synthetic labelled independent groups.
            select_preset("ml-predictor")
            expect(page.locator(".react-flow__node")).to_have_count(4)
            expect(page.locator(".react-flow__edge")).to_have_count(3)
            page.locator(".react-flow__node").filter(has_text="ML Predictor").click()
            shot("01-predictor-schematic")
            trained = run("Train model", "ml-train")
            assert trained["result"]["task"] == "classification"
            assert trained["result"]["group_overlap"] == 0
            model = trained["artifacts"]["model"]
            assert model["schema"] == "waveflow-predictor-v1"
            shot("02-predictor-training")
            button("Use trained model").click()
            button("Run prediction").wait_for()
            # Use fresh feature-only rows, not the training table.
            csv = p / "new-beams.csv"
            csv.write_text("range_m,azimuth_deg\n12,-55\n19,5\n30,55\n")
            page.get_by_label("ML CSV file").set_input_files(str(csv))
            page.locator(".ml-summary").get_by_text("3 rows", exact=False).wait_for()
            predicted = run("Run prediction", "ml-predict")
            assert predicted["result"]["predicted_rows"] == 3
            assert predicted["result"]["train_rows"] == 0
            assert predicted["result"]["scored_rows"] == 0
            shot("03-predictor-inference")
            # Artifacts portable between projects, with no backend state.
            with page.expect_download() as download:
                button("Export attached model").click()
            saved_model = p / "model.json"
            download.value.save_as(str(saved_model))
            assert json.loads(saved_model.read_text()) == model
            with page.expect_download() as download:
                button("Save project", page.locator(".menubar")).click()
            saved_project = p / "project.json"
            download.value.save_as(str(saved_project))
            project_json = json.loads(saved_project.read_text())
            assert project_json["predictor_model"] == model
            assert project_json["dataset"]["rows"] == [[12,-55],[19,5],[30,55]]
            button("New", page.locator(".menubar")).click()
            page.get_by_role("dialog", name="New project").get_by_role("button", name="Blank / Advanced Project", exact=True).click()
            page.locator(".menubar input[type=file]").set_input_files(str(saved_project))
            button("Run prediction").wait_for()
            replay = run("Run prediction", "ml-predict")
            assert replay["rows"] == predicted["rows"]
            button("Detach model").click()
            page.get_by_label("Predictor model JSON file").set_input_files(str(saved_model))
            page.locator(".ml-summary").get_by_text("Frozen", exact=False).wait_for()
            assert run("Run prediction", "ml-predict")["rows"] == predicted["rows"]

            # Demonstrate a separate RF workflow with a frozen model and one
            # new measurement-like synthetic input for the selected fixed scene.
            select_preset("ml-beam")
            page.locator(".react-flow__node").filter(has_text="ML Predictor").click()
            shot("04-ml-beam-schematic")
            beam_train = run("Train model", "ml-train")
            assert beam_train["result"]["task"] == "regression"
            button("Use trained model").click()
            beam_csv = p / "new-angle.csv"
            beam_csv.write_text("measured_bearing_deg,range_m\n65.0,6.7082039\n")
            page.get_by_label("ML CSV file").set_input_files(str(beam_csv))
            page.locator(".ml-summary").get_by_text("1 rows", exact=False).wait_for()
            beam = run("Evaluate ML beam", "ml-beam-evaluate")
            assert beam["result"]["predicted_snr_dB"] is not None
            assert beam["result"]["geometric_snr_dB"] is not None
            assert beam["result"]["train_rows"] == 0
            shot("05-ml-beam-results")
            print("PASS frozen ML prediction, artifact round-trip and native RF bridge", flush=True)
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

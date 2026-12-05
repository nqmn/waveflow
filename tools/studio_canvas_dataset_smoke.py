"""Run real-browser canvas dataset → ML → CSV and project replay.

Build Studio, install Playwright, then:
    python tools/studio_canvas_dataset_smoke.py --screenshots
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

    out = Path(__file__).resolve().parents[1] / "docs/studio/canvas-dataset"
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
            work = Path(temp)
            controls = page.locator(".ml-context")

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def shot(name):
                if args.screenshots:
                    out.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(300)
                    page.screenshot(path=str(out / (name + ".jpg")), type="jpeg", quality=76)
                print("PASS", name, flush=True)

            def run(label, action):
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and
                                          r.request.method == "POST", timeout=60000) as pending:
                    button(label, controls).click()
                r = pending.value
                body = r.json()
                assert r.ok and body["action"] == action, body
                page.locator(".statusbar").get_by_text("Completed · " + action, exact=False).wait_for()
                return body

            def save(label, filename, scope=None):
                with page.expect_download() as pending:
                    button(label, scope).click()
                dest = work / filename
                pending.value.save_as(str(dest))
                return dest

            page.get_by_label("Reference preset").select_option("canvas-dataset")
            expect(page.locator(".react-flow__node")).to_have_count(8)
            expect(page.locator(".react-flow__edge")).to_have_count(7)
            page.locator(".react-flow__node").filter(has_text="Dataset Generator").click()
            expect(page.get_by_label("Builder mode")).to_have_value("canvas")
            shot("01-canvas-generator")
            button("Environment 2D", page.locator(".workspace-tabs")).click()
            shot("07-physical-environment")
            button("Schematic", page.locator(".workspace-tabs")).click()

            generated = run("Generate dataset", "dataset-generate")["dataset"]
            p = generated["provenance"]
            assert p["mode"] == "canvas" and p["task"] == "classification", p
            assert p["target"] == "best_ris_index" and len(p["candidates"]) == 2
            assert len(generated["rows"]) == 100
            assert len(set(row[generated["columns"].index("best_ris_index")] for row in generated["rows"])) == 2
            assert sum(p["engine_counts"].values()) == 200
            expect(page.locator(".ml-summary")).to_contain_text("100 rows")
            shot("02-scene-dataset")
            page.get_by_text("Recorded canvas scene", exact=True).click()
            page.get_by_role("table", name="Recorded canvas positions").scroll_into_view_if_needed()
            shot("08-scene-snapshot")
            page.locator(".dataset-stats").scroll_into_view_if_needed()
            expect(page.get_by_role("img", name="best_ris_index distribution")).to_be_visible()
            shot("03-target-distribution")
            csv_path = save("Export dataset CSV", "canvas.csv")
            json_path = save("Export dataset JSON", "canvas.json")
            assert json.loads(json_path.read_text()) == generated
            with csv_path.open(newline="") as handle:
                rows = list(csv.reader(handle))
            assert rows[0] == generated["columns"]
            assert [[float(v) for v in row] for row in rows[1:]] == generated["rows"]

            button("Use suggested features").click()
            trained = run("Train model", "ml-train")
            model = trained["artifacts"]["model"]
            assert model["task"] == "classification"
            assert model["targets"] == ["best_ris_index"]
            assert model["features"] == p["suggested_features"]
            assert trained["result"]["train_rows"] + trained["result"]["test_rows"] == 100
            assert trained["result"]["duplicate_feature_overlap"] == 0
            shot("04-canvas-ml-training")
            button("Use trained model").click()
            model_path = save("Export attached model", "model.json", controls)
            inferred = run("Run prediction", "ml-predict")
            assert inferred["result"]["predicted_rows"] == 100
            project_path = save("Save project", "project.json", page.locator(".menubar"))
            project = json.loads(project_path.read_text())
            assert project["dataset"] == generated and project["predictor_model"] == model
            # New generic ML workflow, with no canvas or RF nodes.
            page.get_by_label("Reference preset").select_option("ml-predictor")
            expect(page.locator(".react-flow__node")).to_have_count(4)
            page.get_by_label("ML CSV file").set_input_files(str(csv_path))
            expect(page.locator(".ml-summary")).to_contain_text("100 rows")
            button("View dataset", controls).click()
            button("Use suggested features").click()
            button("Schematic", page.locator(".workspace-tabs")).click()
            page.locator(".react-flow__node").filter(has_text="ML Predictor").click()
            page.locator("#prop-algorithm").select_option("random-forest")
            replay_training = run("Train model", "ml-train")
            assert replay_training["artifacts"]["model"] == model
            page.get_by_label("Predictor model JSON file").set_input_files(str(model_path))
            expect(page.locator(".ml-summary")).to_contain_text("Frozen")
            replay = run("Run prediction", "ml-predict")
            assert replay["rows"] == inferred["rows"]
            assert replay["result"]["model_sha256"] == inferred["result"]["model_sha256"]
            shot("05-csv-reloaded")
            page.get_by_label("ML dataset JSON file").set_input_files(str(json_path))
            expect(page.locator(".ml-summary")).to_contain_text("Generated canvas RF simulation")
            assert run("Run prediction", "ml-predict")["rows"] == inferred["rows"]

            # Saved scene/project reload, then choose one RIS and generate azimuth.
            button("New", page.locator(".menubar")).click()
            page.get_by_role("dialog", name="New project").get_by_role("button", name="Blank / Advanced Project", exact=True).click()
            page.locator(".menubar input[type=file]").set_input_files(str(project_path))
            expect(page.locator(".ml-summary")).to_contain_text("100 rows")
            button("Detach model", controls).click()
            button("Schematic", page.locator(".workspace-tabs")).click()
            page.locator(".react-flow__node").filter(has_text="Dataset Generator").click()
            page.locator("#prop-panelMode").select_option("selected")
            second = run("Generate dataset", "dataset-generate")["dataset"]
            assert second["provenance"]["target"] == "beam_azimuth_deg"
            assert second["provenance"]["task"] == "regression"
            assert len(second["provenance"]["candidates"]) == 1
            button("Use suggested features").click()
            single = run("Train model", "ml-train")
            assert single["artifacts"]["model"]["targets"] == ["beam_azimuth_deg"]
            assert single["artifacts"]["model"]["task"] == "regression"
            shot("06-single-panel-regression")
            # Add a Human marker through the library, then sample a short
            # trajectory around that marker instead of the original UE.
            page.get_by_label("Reference preset").select_option("canvas-dataset")
            page.locator(".palette-item").filter(has_text="Human target").click()
            expect(page.locator(".react-flow__node")).to_have_count(9)
            for axis, coordinate in (("x", "3"), ("y", "5"), ("z", "1.2")):
                field = page.locator("#prop-" + axis)
                field.fill(coordinate)
                field.press("Tab")
            human_node = page.locator(".react-flow__node").filter(has_text="Human target")
            box = human_node.bounding_box()
            canvas = page.locator(".canvas-area").bounding_box()
            # Move the purely schematic marker out of the ML chain. This
            # must not modify the physical coordinates just entered.
            page.mouse.move(box["x"] + 40, box["y"] + 22)
            page.mouse.down()
            page.mouse.move(canvas["x"] + canvas["width"] * .83, canvas["y"] + 92, steps=12)
            page.mouse.up()
            page.locator(".react-flow__node").filter(has_text="Dataset Generator").click()
            page.locator("#prop-targetSource").select_option("human")
            page.locator("#prop-sampling").select_option("trajectory")
            page.locator("#prop-panelMode").select_option("selected")
            page.locator("#prop-samples").fill("8")
            page.locator("#prop-samples").press("Tab")
            shot("09-human-trajectory")
            human = run("Generate dataset", "dataset-generate")["dataset"]
            assert human["provenance"]["parameters"]["targetSource"] == "human"
            assert len(human["rows"]) == 8
            assert human["rows"][0][human["columns"].index("ue_x")] == 2
            assert human["rows"][-1][human["columns"].index("ue_x")] == 4
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

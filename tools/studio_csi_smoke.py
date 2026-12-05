"""Real-browser CSI generation, raw sequence preparation and frozen ML replay.

Build Studio and install Playwright, then run:
    python tools/studio_csi_smoke.py --screenshots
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
    from studio_browser_auth import create_smoke_app, browser_sign_in
    from playwright.sync_api import sync_playwright, expect
    from werkzeug.serving import make_server

    out = Path(__file__).resolve().parents[1] / "docs/studio/csi"
    server = make_server("127.0.0.1", 0, create_smoke_app())
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw, TemporaryDirectory() as temp:
            browser = pw.chromium.launch(executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"])
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            browser_sign_in(page, f"http://127.0.0.1:{server.server_port}/studio/")
            page.locator(".react-flow__node").first.wait_for()
            work = Path(temp)
            controls = page.locator(".ml-context")

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def shot(name):
                if args.screenshots:
                    out.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(250)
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

            page.get_by_label("Reference preset").select_option("csi-dataset")
            page.locator(".react-flow__node").filter(has_text="Dataset Generator").click()
            expect(page.get_by_label("Builder mode")).to_have_value("csi-time-series")
            shot("01-csi-generator")
            generated = run("Generate dataset", "dataset-generate")
            data = generated["dataset"]
            raw = generated["raw_dataset"]
            p = data["provenance"]
            assert p["mode"] == "csi-time-series" and p["task"] == "regression"
            assert p["suggested_targets"] == ["future_ris1_re", "future_ris1_im"]
            assert raw["source_kind"] == "generated-csi-raw"
            assert len(data["rows"]) < len(raw["rows"])
            shot("02-csi-dataset")
            raw_csv = save("Export raw CSI CSV", "raw.csv")
            json_path = save("Export dataset JSON", "windows.json")
            csv_path = save("Export dataset CSV", "windows.csv")
            assert json.loads(json_path.read_text()) == data
            with raw_csv.open(newline="") as f:
                exported = list(csv.reader(f))
            assert exported[0] == raw["columns"]
            assert [[float(v) for v in row] for row in exported[1:]] == raw["rows"]
            button("Use suggested features").click()
            trained = run("Train model", "ml-train")
            model = trained["artifacts"]["model"]
            assert model["targets"] == p["suggested_targets"]
            assert trained["result"]["split_strategy"] == "csi-trajectory-holdout"
            assert trained["result"]["nmse"] >= 0
            assert trained["result"]["persistence_nmse"] >= 0
            shot("03-csi-forecasting")
            button("Use trained model").click()
            model_path = save("Export attached model", "model.json", controls)
            inferred = run("Run prediction", "ml-predict")
            shot("04-csi-frozen-inference")

            # Independent generic ML workflow: import raw, then use the
            # existing wired Preprocessing node to build exactly the same lag rows.
            page.get_by_label("Reference preset").select_option("ml-predictor")
            page.get_by_label("ML CSV file").set_input_files(str(raw_csv))
            expect(page.locator(".ml-summary")).to_contain_text(str(len(raw["rows"])) + " rows")
            button("Schematic", page.locator(".workspace-tabs")).click()
            page.locator(".react-flow__node").filter(has_text="Preprocessing").click()
            shot("05-raw-csi-preprocessing")
            prepared = run("Prepare CSI windows", "csi-window")["dataset"]
            assert prepared["columns"] == data["columns"] and prepared["rows"] == data["rows"]
            button("Use suggested features").click()
            shot("06-prepared-csi")
            page.get_by_label("Predictor model JSON file").set_input_files(str(model_path))
            expect(page.locator(".ml-summary")).to_contain_text("Frozen")
            replay = run("Run prediction", "ml-predict")
            assert replay["rows"] == inferred["rows"]
            assert replay["result"]["model_sha256"] == inferred["result"]["model_sha256"]
            # Windowed CSV can also be loaded directly.
            page.get_by_label("ML CSV file").set_input_files(str(csv_path))
            expect(page.locator(".ml-summary")).to_contain_text("Frozen")
            assert run("Run prediction", "ml-predict")["rows"] == inferred["rows"]
            shot("07-csi-csv-replay")
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

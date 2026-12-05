"""Optional real-browser Studio smoke test and documentation screenshot capture.

Run from a checkout after installing the web extra and building Studio:
    pip install playwright
    python -m playwright install chromium
    python tools/studio_smoke.py --screenshots
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="Optional path to an installed Chromium executable")
    parser.add_argument("--screenshots", action="store_true", help="Refresh docs/studio screenshots")
    args = parser.parse_args()
    from playwright.sync_api import expect, sync_playwright
    from werkzeug.serving import make_server
    from studio_browser_auth import create_smoke_app, browser_sign_in

    root = Path(__file__).resolve().parents[1]
    out = root / "docs" / "studio"
    assert (root / "app/static/studio/index.html").exists(), "Build Studio first"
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

            def screenshot(name):
                if args.screenshots:
                    out.mkdir(parents=True, exist_ok=True)
                    page.wait_for_timeout(250)
                    page.screenshot(path=str(out / (name + ".jpg")), type="jpeg", quality=72)
                print(f"PASS {name}", flush=True)

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def dock(name):
                button(name, page.locator(".dock-tabs")).click()

            def preset(name):
                page.get_by_label("Reference preset").select_option(name)

            def run(label, action):
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run")
                                          and r.request.method == "POST") as response:
                    button(label, page.locator(".simulation-ribbon")).click()
                r = response.value
                body = r.json()
                assert r.ok and "result" in body, body
                assert body["action"] == action, body
                page.locator(".statusbar").get_by_text("Completed · " + action).wait_for()
                return body

            def cli(command, ok=True):
                inp = page.get_by_label("WaveFlow CLI command")
                inp.fill(command)
                with page.expect_response(lambda r: r.url.endswith("/studio/api/cli")) as response:
                    inp.press("Enter")
                r = response.value
                body = r.json()
                assert r.ok == ok, body
                if ok:
                    page.locator(".terminal-output").get_by_text(body["output"], exact=True).last.wait_for()
                else:
                    page.locator(".terminal-output").get_by_text("Error: " + body["error"], exact=True).wait_for()
                return body

            assert page.locator(".react-flow__node").count() == 3
            assert page.locator(".react-flow__edge").count() == 2
            screenshot("01-schematic")
            # Editing an inspector field, undoing and redoing are real project mutations.
            field = page.locator("#prop-arraySize")
            initial = field.input_value()
            field.fill("8")
            field.press("Enter")
            assert field.input_value() == "8"
            button("Undo", page.locator(".menubar")).click()
            assert field.input_value() == initial
            button("Redo", page.locator(".menubar")).click()
            assert field.input_value() == "8"
            preset("indoor")
            connected = run("Connect", "connect")
            assert "snr_dB" in connected["result"]
            dock("Phase matrix")
            page.get_by_role("img", name="Quantized RIS phase matrix").wait_for()
            screenshot("02-phase")
            button("Environment 2D", page.locator(".workspace-tabs")).click()
            page.get_by_role("img", name="Physical network environment").wait_for()
            screenshot("03-environment")
            button("Scene 3D", page.locator(".workspace-tabs")).click()
            page.locator(".canvas-area canvas").wait_for()
            screenshot("04-scene")
            button("Schematic", page.locator(".workspace-tabs")).click()
            sweep = run("Sweep", "sweep")
            assert len(sweep["trace"]) > 0
            page.get_by_role("img", name="Measured beam sweep").wait_for()
            screenshot("05-sweep")
            wave = run("OFDM", "waveform")
            assert wave["instruments"]["source"] == "OFDM TX source"
            page.get_by_role("img", name="OFDM TX · in-phase").wait_for()
            screenshot("06-waveform")
            dock("Spectrum")
            page.get_by_role("img", name="OFDM TX spectrum").wait_for()
            screenshot("07-spectrum")
            dock("Constellation")
            page.get_by_role("img", name="OFDM TX constellation").wait_for()
            screenshot("08-constellation")
            paths = run("Paths", "paths")
            assert len(paths["paths"]) > 0
            screenshot("09-paths")

            # Verify terminal execution uses current project, history and error feedback.
            dock("Terminal")
            button("Clear", page.locator(".terminal-input")).click()
            assert "AP1" in cli("status")["output"]
            assert "snr_dB" in cli("connect AP1 RIS1 UE1")["result"]
            cli("status")
            screenshot("10-terminal")
            cli("ls /", ok=False)
            page.get_by_label("WaveFlow CLI command").press("ArrowUp")
            assert page.get_by_label("WaveFlow CLI command").input_value() == "ls /"
            page.get_by_label("WaveFlow CLI command").fill("")

            # Cascade preset + drag/drop onto a wire (splice into its RF chain).
            preset("cascade")
            chain = run("Cascade", "cascade")
            assert chain["result"]["engine"] == "scikit-rf"
            screenshot("11-cascade")
            expect(page.locator(".react-flow__node")).to_have_count(4)
            expect(page.locator(".react-flow__edge-path")).to_have_count(3)
            # Wait until React Flow has fitted the replacement preset before measuring its wire.
            page.wait_for_timeout(250)
            target = page.locator(".schematic")
            point = page.locator(".react-flow__edge-path").first.evaluate(
                """el => { const p = el.getPointAtLength(el.getTotalLength()/2)
                .matrixTransform(el.getScreenCTM()); return {x:p.x,y:p.y}; }"""
            )
            rect = target.bounding_box()
            atten = page.locator(".palette-item").filter(has_text="Attenuator")
            atten.drag_to(target, target_position={"x": point["x"] - rect["x"],
                                                    "y": point["y"] - rect["y"]})
            assert page.locator(".react-flow__node").count() == 5, "Drag/drop insertion failed"
            expect(page.locator(".react-flow__edge")).to_have_count(4)
            updated = run("Cascade", "cascade")
            assert abs(updated["result"]["gain_dB"] - (chain["result"]["gain_dB"] - 3)) < 1e-7
            screenshot("12-insert")
            with page.expect_download() as event:
                button("Save project", page.locator(".menubar")).click()
            saved = Path(temp) / "project.waveflow.json"
            event.value.save_as(str(saved))
            assert len(json.loads(saved.read_text())["nodes"]) == 5
            button("New", page.locator(".menubar")).click()
            page.keyboard.press("Escape")
            page.get_by_role("dialog").wait_for(state="hidden")
            page.locator(".menubar input[type=file]").set_input_files(str(saved))
            page.wait_for_function("document.querySelectorAll('.react-flow__node').length === 5")
            print("PASS project export/import", flush=True)
            preset("indoor")
            page.get_by_label("Search component library").fill("Camera")
            page.locator(".palette-item").filter(has_text="Camera").click()
            page.get_by_label("Execution mode").select_option("replay")
            page.get_by_label("Load sensor replay JSON").wait_for(state="attached")
            page.get_by_label("Search component library").fill("")
            page.get_by_title("Dark theme").click()
            screenshot("13-sensor-replay")
            page.get_by_title("Collapse or expand lower panel").click()
            assert page.locator(".dock-content").count() == 0
            page.get_by_title("Collapse or expand lower panel").click()
            assert page.locator(".dock-content").count() == 1
            assert not errors, errors
            browser.close()
            print("Studio browser smoke passed", flush=True)
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

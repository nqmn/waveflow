"""Authenticated Studio temporal/experiment browser regression and visual evidence."""
import argparse
import csv
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server
from studio_browser_auth import browser_sign_in, create_smoke_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[1] / "docs/studio/maturity"
    if args.screenshots:
        output.mkdir(parents=True, exist_ok=True)
    server = make_server("127.0.0.1", 0, create_smoke_app(), threaded=True)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/studio/"
    try:
        with sync_playwright() as pw, TemporaryDirectory() as tmp:
            browser = pw.chromium.launch(executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"])
            page = browser.new_page(viewport={"width": 1600, "height": 1000}, accept_downloads=True,
                                    reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            browser_sign_in(page, url)
            page.locator(".react-flow__node").first.wait_for()

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def tab(name):
                button(name, page.locator(".workspace-tabs")).click()

            def shot(name, heading=None):
                if heading:
                    page.get_by_role("heading", name=heading, exact=True).evaluate(
                        "el => el.scrollIntoView({block: 'start'})")
                if args.screenshots:
                    page.screenshot(path=str(output / (name + ".jpg")), quality=84, animations="disabled")
                print("PASS", name, flush=True)

            def execute(label, action):
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and r.request.method == "POST",
                                          timeout=90000) as event:
                    button(label).click()
                response = event.value
                body = response.json()
                assert response.ok and body["action"] == action, body
                return body

            def download(label, path):
                with page.expect_download() as event:
                    button(label).click()
                dest = Path(tmp) / path
                event.value.save_as(str(dest))
                return dest.read_text()

            # Motion and per-tick native graph evidence.
            tab("Temporal")
            page.get_by_label("Ticks", exact=True).fill("4")
            page.get_by_label("Tick interval (s)", exact=True).fill("0.5")
            page.get_by_label("UE1 Vx (m/s)", exact=True).fill("2")
            shot("01-temporal-clock")
            temporal = execute("Run temporal graph", "temporal-run")
            ticks = temporal["temporal"]["ticks"]
            assert [t["time_s"] for t in ticks] == [0, .5, 1, 1.5]
            assert [t["seed"] for t in ticks] == [42, 43, 44, 45]
            assert ticks[-1]["positions_m"]["UE1"][0] - ticks[0]["positions_m"]["UE1"][0] == 3
            page.get_by_label("Timeline tick").select_option("3")
            expect(page.locator('.graph-node[data-node-id="UE1"]')).to_be_visible()
            shot("02-temporal-timeline", "Timeline")
            evidence = json.loads(download("Export temporal evidence", "temporal.json"))
            assert evidence["run"] == temporal
            project = evidence["project"]

            # Static factorial case sweep: changing Tx power changes native SNR by 10 dB.
            tab("Experiments")
            page.get_by_label("Replicate seeds").fill("42, 43")
            page.get_by_label("Factor 1 values").fill("[10,20]")
            shot("03-experiment-design")
            experiment = execute("Run experiment", "experiment-run")
            assert experiment["result"]["runs"] == 4
            summaries = experiment["experiment"]["summaries"]
            a, b = [s["metrics"]["snr_dB"]["mean"] for s in summaries]
            assert math.isclose(b-a, 10, abs_tol=1e-8)
            expect(page.get_by_role("heading", name="Case summaries")).to_be_visible()
            shot("04-experiment-results", "Case summaries")
            assert json.loads(download("Export experiment JSON", "experiment.json")) == experiment
            rows = list(csv.DictReader(io.StringIO(download("Export experiment CSV", "experiment.csv"))))
            assert len(rows) == 4 and [int(r["seed"]) for r in rows] == [42, 43, 42, 43]

            # Temporal experiment uses last tick, and editing the clock invalidates it.
            page.get_by_label("Experiment execution mode").select_option("temporal-run")
            expect(page.get_by_role("heading", name="No current experiment evidence")).to_be_visible()
            study = execute("Run experiment", "experiment-run")
            assert all(r["final_tick"] == 3 for r in study["experiment"]["rows"])
            assert study["experiment"]["manifest"]["metric_semantics"] == "final-tick"
            tab("Temporal")
            page.get_by_label("Ticks", exact=True).fill("3")
            expect(page.get_by_role("heading", name="No current temporal evidence")).to_be_visible()
            tab("Experiments")
            expect(page.get_by_role("heading", name="No current experiment evidence")).to_be_visible()
            print("PASS temporal experiment and stale evidence invalidation", flush=True)

            # A feedback cycle must be accepted on import only through explicit Control Delay.
            def delay(ident, angle, x):
                return {"id": ident, "name": ident, "type": "control-delay", "x": 0, "y": 0, "z": 0,
                        "dx": x, "dy": 150, "params": {"initialAzimuthDeg": angle}}
            loop = {**project, "name": "Atomic unit-delay loop", "nodes": [delay("D1", 10, 100), delay("D2", -40, 420)],
                    "selection": {"ap": "", "ris": "", "ue": ""}, "edges": [
                    {"id": "D1-D2", "source": "D1", "target": "D2", "sourceHandle": "control-out", "targetHandle": "control-in"},
                    {"id": "D2-D1", "source": "D2", "target": "D1", "sourceHandle": "control-out", "targetHandle": "control-in"}]}
            path = Path(tmp) / "feedback.json"
            path.write_text(json.dumps(loop))
            page.locator(".menubar input[type=file]").set_input_files(str(path))
            expect(page.locator(".project-title b")).to_have_text(loop["name"])
            expect(page.locator(".react-flow__node")).to_have_count(2)
            shot("05-delay-schematic")
            tab("Temporal")
            page.get_by_label("Ticks", exact=True).fill("3")
            feedback = execute("Run temporal graph", "temporal-run")
            actual = [[n["summary"]["azimuth_deg"] for n in t["graph"]["nodes"]] for t in feedback["temporal"]["ticks"]]
            assert actual == [[10, -40], [-40, 10], [10, -40]], actual
            page.get_by_label("Timeline tick").select_option("1")
            expect(page.locator('.graph-node[data-node-id="D1"]')).to_be_visible()
            shot("06-delay-evidence", "Timeline")
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


if __name__ == "__main__":
    main()

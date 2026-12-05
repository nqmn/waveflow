"""Authenticated browser regression for the typed component execution engine.

Run from the repo root after building Studio. --screenshots refreshes the
engineering screenshots under docs/studio/graph from real executions.
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from studio_browser_auth import create_smoke_app, browser_sign_in
from app.studio_templates import get_template


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[1] / "docs/studio/graph"
    if args.screenshots:
        output.mkdir(parents=True, exist_ok=True)
    server = make_server("127.0.0.1", 0, create_smoke_app(), threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/studio/"
    try:
        with sync_playwright() as pw, TemporaryDirectory() as tmp:
            browser = pw.chromium.launch(executable_path=args.chromium,
                                         args=["--no-sandbox", "--enable-unsafe-swiftshader",
                                               "--use-angle=swiftshader"])
            page = browser.new_page(viewport={"width": 1600, "height": 1000},
                                    device_scale_factor=1, accept_downloads=True,
                                    reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            browser_sign_in(page, url)
            page.locator(".react-flow__node").first.wait_for()

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def shot(name):
                if args.screenshots:
                    page.screenshot(path=str(output / (name + ".jpg")), quality=86,
                                    animations="disabled")
                print("PASS", name, flush=True)

            def execute(expected_nodes):
                with page.expect_response(
                    lambda r: r.url.endswith("/studio/api/run") and r.request.method == "POST",
                    timeout=90000,
                ) as event:
                    button("Run graph").click()
                response = event.value
                payload = response.json()
                assert response.ok, payload
                assert payload["action"] == "graph-run"
                assert payload["result"]["executed_nodes"] == expected_nodes
                expect(page.get_by_role("heading", name="Graph results")).to_be_visible()
                expect(page.locator(".graph-node")).to_have_count(expected_nodes)
                return payload

            def reference(slug):
                t = get_template(slug)
                button("Reference templates", page.locator(".menubar")).click()
                dialog = page.get_by_role("dialog", name="Reference templates")
                dialog.locator(".reference-option").filter(has_text=t["title"]).click()
                button("Load template", dialog).click()
                expect(dialog).not_to_be_visible()
                return t

            page.get_by_label("Reference preset").select_option("component-graph")
            expect(page.locator(".react-flow__node")).to_have_count(6)
            shot("01-wired-rf-steering")
            run = execute(6)
            assert {n["type"] for n in run["graph"]["nodes"]} == {
                "codebook", "phase-controller", "ap", "ris", "ue", "rf-metrics"}
            shot("02-graph-execution")
            metric = page.locator('[data-node-id="MET1"]')
            metric.scroll_into_view_if_needed()
            metric.get_by_role("button", name="sensor-out", exact=False).click()
            expect(metric.get_by_role("button", name="Export dataset CSV")).to_be_visible()
            shot("03-rf-metric-artifact")
            with page.expect_download() as event:
                button("Export graph evidence").click()
            path = Path(tmp) / "graph-evidence.json"
            event.value.save_as(str(path))
            evidence = json.loads(path.read_text())
            assert evidence["run"]["result"]["graph_sha256"] == run["result"]["graph_sha256"]
            assert len(evidence["project"]["nodes"]) == 6

            # A new project must invalidate the previous evidence instead of
            # allowing it to be exported alongside the changed design.
            page.get_by_label("Reference preset").select_option("cascade")
            expect(button("Schematic", page.locator(".workspace-tabs"))).to_be_visible()
            button("Graph results", page.locator(".workspace-tabs")).click()
            expect(page.get_by_role("heading", name="No current graph result")).to_be_visible()
            assert page.get_by_role("button", name="Export graph evidence").count() == 0
            execute(4)

            page.get_by_label("Reference preset").select_option("sensor-graph")
            multi = execute(11)
            assert {"lidar", "camera", "radar"} <= {n["type"] for n in multi["graph"]["nodes"]}
            shot("07-multisensor-steering")

            t = reference("05-lidar-human")
            button("Schematic", page.locator(".workspace-tabs")).click()
            shot("04-lidar-ml-rf-graph")
            sensor_run = execute(len(t["project"]["nodes"]))
            assert any(n["outputs"].get("sensor-out", {}).get("kind") == "research-result"
                       for n in sensor_run["graph"]["nodes"])
            shot("05-lidar-graph-results")

            # Frozen criteria validate the migrated graph result, not a separate legacy run.
            with page.expect_response(lambda r: r.url.endswith("/studio/api/templates/validate"),
                                      timeout=90000) as event:
                button("Validate results").click()
            assert event.value.ok and event.value.json()["status"] == "pass"
            assert not event.value.json()["modified"]
            assert event.value.json()["graph_run"]["result"]["graph_sha256"] == sensor_run["result"]["graph_sha256"]

            t = reference("18-csi-basic")
            csi_run = execute(len(t["project"]["nodes"]))
            predict = next(n for n in csi_run["graph"]["nodes"] if n["type"] == "ml-predictor")
            assert predict["outputs"]["control-out"]["value"]["result"]["predicted_rows"] > 0
            node = page.locator(f'[data-node-id="{predict["id"]}"]')
            node.scroll_into_view_if_needed()
            node.get_by_role("button", name="control-out", exact=False).click()
            expect(node.get_by_role("button", name="Export frozen model")).to_be_visible()
            shot("06-csi-frozen-model")
            assert not node.get_by_role("button", name="Use model in project").count()
            # The research policy requires a held-out training split. Exercise
            # reusable frozen inference independently in the generic CSI graph.
            page.get_by_label("Reference preset").select_option("csi-dataset")
            expect(page.locator(".react-flow__node")).to_have_count(7)
            standalone_count = 7
            standalone = execute(standalone_count)
            predict = next(n for n in standalone["graph"]["nodes"] if n["type"] == "ml-predictor")
            node = page.locator(f'[data-node-id="{predict["id"]}"]')
            node.scroll_into_view_if_needed()
            node.get_by_role("button", name="control-out", exact=False).click()
            node.get_by_role("button", name="Use model in project").click()
            button("Graph results", page.locator(".workspace-tabs")).click()
            expect(page.get_by_role("heading", name="No current graph result")).to_be_visible()
            frozen = execute(standalone_count)
            frozen_predict = next(n for n in frozen["graph"]["nodes"] if n["type"] == "ml-predictor")
            assert frozen_predict["outputs"]["control-out"]["value"]["result"]["train_rows"] == 0
            shot("08-frozen-inference")
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()

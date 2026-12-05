"""Authenticated browser regressions for sample-level baseband evidence."""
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
from studio_browser_auth import create_smoke_app, browser_sign_in


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[1] / "docs/studio/baseband"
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
            page = browser.new_page(viewport={"width": 1600, "height": 1000},
                                    accept_downloads=True, reduced_motion="reduce")
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            browser_sign_in(page, url)
            page.locator(".react-flow__node").first.wait_for()

            def button(name, scope=None):
                return (scope or page).get_by_role("button", name=name, exact=True)

            def tab(name):
                button(name, page.locator(".workspace-tabs")).click()

            def shot(name, target=None):
                if target is not None:
                    target.evaluate("el => el.scrollIntoView({block: 'start'})")
                if args.screenshots:
                    page.screenshot(path=str(output / (name + ".jpg")), quality=84, animations="disabled")
                print("PASS", name, flush=True)

            def execute(label="Run graph", action="graph-run"):
                with page.expect_response(lambda r: r.url.endswith("/studio/api/run") and r.request.method == "POST",
                                          timeout=90000) as event:
                    button(label).click()
                response = event.value
                body = response.json()
                assert response.ok and body["action"] == action, body
                return body

            def download(label, path, scope=None):
                with page.expect_download() as event:
                    button(label, scope).click()
                dest = Path(tmp) / path
                event.value.save_as(str(dest))
                return dest.read_text()

            def node(ident):
                return page.locator(f'.graph-node[data-node-id="{ident}"]')

            def expand(ident, port):
                block = node(ident)
                block.get_by_role("button", name=port, exact=False).click()
                return block

            def records(run):
                return {n["id"]: n for n in run["graph"]["nodes"]}

            page.get_by_label("Reference preset").select_option("iq-ris")
            expect(page.locator(".react-flow__node")).to_have_count(6)
            shot("01-coherent-ris-schematic")
            response = execute()
            expect(page.get_by_role("heading", name="Graph results")).to_be_visible()
            r = records(response)
            assert len(r) == 6
            assert r["RIS1"]["summary"]["oracle_focus"] is True
            assert set(r["RIS1"]["summary"]["phase_states"]) <= {0, 1}
            assert {e["domain"] for e in response["graph"]["edges"]} == {"iq", "reference"}
            branches = [r[n]["outputs"]["iq-out"]["value"]["samples"] for n in ("PATH1", "RIS1")]
            summed = r["SUM1"]["outputs"]["iq-out"]["value"]["samples"]
            for a, b, c in zip(*branches, summed):
                assert math.isclose(a["real"] + b["real"], c["real"], abs_tol=1e-12)
                assert math.isclose(a["imag"] + b["imag"], c["imag"], abs_tol=1e-12)
            assert r["RX1"]["summary"]["ber"] == 0
            rx = expand("RX1", "sensor-out")
            expect(rx.get_by_role("img", name="Received payload constellation")).to_be_visible()
            expect(rx.get_by_role("img", name="Equalized payload constellation")).to_be_visible()
            shot("02-ris-receiver", rx)
            tx = expand("TX1", "iq-out")
            expect(tx.get_by_role("img", name="I · complex envelope")).to_be_visible()
            expect(tx.get_by_role("img", name="Q · complex envelope")).to_be_visible()
            expect(tx.get_by_role("img", name="Relative baseband spectrum")).to_be_visible()
            shot("03-iq-waveform", tx)
            export = list(csv.DictReader(io.StringIO(download("Export I/Q CSV", "samples.csv", tx))))
            actual = r["TX1"]["outputs"]["iq-out"]["value"]
            assert len(export) == len(actual["samples"])
            for index, row in enumerate(export):
                assert int(row["sample_index"]) == index
                assert float(row["time_s"]) == index / actual["sample_rate_hz"]
                assert float(row["i_sqrt_mw"]) == actual["samples"][index]["real"]
                assert float(row["q_sqrt_mw"]) == actual["samples"][index]["imag"]
            evidence = json.loads(download("Export graph evidence", "graph.json"))
            assert evidence["run"] == response
            # Actual receiver coordinates change channel geometry at each tick.
            tab("Temporal")
            page.get_by_label("Ticks", exact=True).fill("3")
            page.get_by_label("Tick interval (s)", exact=True).fill("0.5")
            page.get_by_label("RX1 Vy (m/s)", exact=True).fill("2")
            temporal = execute("Run temporal graph", "temporal-run")
            ticks = temporal["temporal"]["ticks"]
            assert [t["positions_m"]["RX1"][1] for t in ticks] == [4, 5, 6]
            assert records(ticks[0])["PATH1"]["summary"]["distance_m"] != records(ticks[2])["PATH1"]["summary"]["distance_m"]
            shot("04-receiver-motion", page.get_by_role("heading", name="Timeline", exact=True))
            tab("Experiments")
            page.get_by_label("Replicate seeds").fill("42,43")
            page.get_by_label("Factor 1 values").fill("[10,20]")
            experiment = execute("Run experiment", "experiment-run")
            assert experiment["result"]["runs"] == 4
            rows = experiment["experiment"]["rows"]
            assert all(0 <= row["metrics"]["evm_rms"] < 1 for row in rows)
            assert all(rows[index]["metrics"]["evm_rms"] > rows[index + 2]["metrics"]["evm_rms"] for index in range(2))
            shot("05-iq-experiment", page.get_by_role("heading", name="Case summaries"))
            # New preset clears the prior graph/temporal/experiment evidence.
            page.get_by_label("Reference preset").select_option("iq-ofdm")
            expect(page.locator(".react-flow__node")).to_have_count(5)
            tab("Graph results")
            expect(page.get_by_role("heading", name="No current graph result")).to_be_visible()
            tab("Schematic")
            shot("06-ofdm-schematic")
            ofdm = execute()
            r = records(ofdm)
            assert r["RX1"]["summary"]["waveform"] == "ofdm-qpsk"
            assert r["RX1"]["summary"]["ber"] == 0
            value = r["RX1"]["outputs"]["sensor-out"]["value"]
            assert len(value["estimated_csi"]) == 64
            rx = expand("RX1", "sensor-out")
            expect(rx.get_by_role("img", name="Pilot-estimated CSI magnitude")).to_be_visible()
            expect(rx.get_by_role("img", name="Pilot-estimated CSI phase")).to_be_visible()
            shot("07-ofdm-pilot-csi", rx)
            rx = expand("RX1", "data-out")
            rows = list(csv.DictReader(io.StringIO(download("Export dataset CSV", "csi.csv", rx))))
            assert len(rows) == 64
            for index, (row, h) in enumerate(zip(rows, value["estimated_csi"])):
                assert int(row["subcarrier_index"]) == index
                assert float(row["csi_re"]) == h["real"]
                assert float(row["csi_im"]) == h["imag"]
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


if __name__ == "__main__":
    main()

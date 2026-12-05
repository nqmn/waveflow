"""Browser verification of the Studio visual system against the real Flask API.

Build Studio and install the web extra + Playwright first.
    PYTHONPATH=. python tools/studio_visual_smoke.py --chromium /path/to/chromium
Use --screenshots to capture light/dark/wizard evidence into docs/studio/visual.
"""
import argparse
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from studio_browser_auth import create_smoke_app, browser_sign_in


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    target = Path(__file__).resolve().parents[1] / "docs/studio/visual"
    if args.screenshots:
        target.mkdir(parents=True, exist_ok=True)

    server = make_server("127.0.0.1", 0, create_smoke_app(), threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/studio/"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"],
            )
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            browser_sign_in(page, url)
            page.locator(".react-flow__node").first.wait_for()
            assert page.locator(".react-flow__node").count() == 3
            assert page.locator(".react-flow__edge").count() == 2
            assert page.locator(".studio").get_attribute("data-theme") == "light"
            assert page.locator(".center").evaluate("el => getComputedStyle(el).borderRadius") == "12px"
            assert page.locator(".schematic").evaluate("el => getComputedStyle(el).animationName") == "studioFadeIn"

            def capture(label):
                if args.screenshots:
                    page.screenshot(path=str(target / (label + ".jpg")), quality=88, animations="disabled")
                print("PASS", label, flush=True)

            # Observe the actual request in flight; continue to the real backend.
            def verify_busy(route):
                try:
                    assert page.locator(".studio").get_attribute("data-busy") == "true"
                    assert page.locator(".topbar").evaluate(
                        'el => getComputedStyle(el, "::after").animationName'
                    ) == "studioScan"
                finally:
                    route.continue_()

            page.route("**/studio/api/run", verify_busy, times=1)
            with page.expect_response(lambda r: r.url.endswith("/studio/api/run")) as response:
                page.locator(".simulation-ribbon").get_by_role("button", name="Connect", exact=True).click()
            body = response.value.json()
            assert response.value.ok and "snr_dB" in body["result"]
            page.locator(".statusbar").get_by_text("Completed · connect").wait_for()
            assert page.locator(".studio").get_attribute("data-busy") == "false"
            assert "—" not in page.locator(".ribbon-kpis").inner_text()
            capture("01-light-workspace")

            page.get_by_title("Dark theme").click()
            assert page.locator(".studio").get_attribute("data-theme") == "dark"
            assert page.locator(".center").evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(19, 31, 51)"
            capture("02-dark-workspace")

            page.locator(".workspace-tabs").get_by_role("button", name="Environment 2D", exact=True).click()
            page.get_by_role("img", name="Physical network environment").wait_for()
            page.locator(".workspace-tabs").get_by_role("button", name="Scene 3D", exact=True).click()
            page.locator(".canvas-area canvas").wait_for()
            capture("03-dark-scene")

            page.get_by_title("Light theme").click()
            page.get_by_title("New project", exact=True).click()
            wizard = page.get_by_role("dialog")
            wizard.wait_for()
            assert wizard.evaluate("el => getComputedStyle(el).animationName") == "studioDialogIn"
            capture("04-new-project")
            wizard.get_by_role("button", name="Guided Wizard", exact=False).click()
            capture("05-guided-workflows")
            page.keyboard.press("Escape")
            wizard.wait_for(state="hidden")

            page.get_by_role("button", name="Reference templates", exact=True).click()
            library = page.get_by_role("dialog", name="Reference templates")
            expect(library.get_by_role("button", name="Load template")).to_be_enabled()
            capture("06-reference-library")
            library.get_by_role("button", name="Close template library").click()

            # The presentation must not interfere with the graph coordinate
            # system, drag/drop insertion, undo/redo or the resizable dock.
            page.locator(".workspace-tabs").get_by_role("button", name="Schematic", exact=True).click()
            page.get_by_label("Reference preset").select_option("cascade")
            expect(page.locator(".react-flow__node")).to_have_count(4)
            wire = page.locator(".react-flow__edge-path").first
            wire.wait_for(state="attached")
            point = wire.evaluate("""el => {
                const p = el.getPointAtLength(el.getTotalLength()/2)
                    .matrixTransform(el.getScreenCTM());
                return {x:p.x,y:p.y};
            }""")
            schematic = page.locator(".schematic")
            rect = schematic.bounding_box()
            page.locator(".palette-item").filter(has_text="Attenuator").drag_to(
                schematic, target_position={"x":point["x"]-rect["x"], "y":point["y"]-rect["y"]}
            )
            expect(page.locator(".react-flow__node")).to_have_count(5)
            expect(page.locator(".react-flow__edge")).to_have_count(4)
            page.locator(".menubar").get_by_role("button", name="Undo", exact=True).click()
            expect(page.locator(".react-flow__node")).to_have_count(4)
            page.locator(".menubar").get_by_role("button", name="Redo", exact=True).click()
            expect(page.locator(".react-flow__node")).to_have_count(5)
            page.get_by_title("Collapse or expand lower panel").click()
            expect(page.locator(".dock-content")).to_have_count(0)
            page.get_by_title("Collapse or expand lower panel").click()
            expect(page.locator(".dock-content")).to_have_count(1)
            print("PASS wire insertion, undo/redo and dock", flush=True)

            reduced = browser.new_page(viewport={"width": 1024, "height": 768}, reduced_motion="reduce")
            browser_sign_in(reduced, url)
            reduced.locator(".react-flow__node").first.wait_for()
            assert reduced.locator(".schematic").evaluate("el => getComputedStyle(el).animationName") == "none"
            assert reduced.locator(".simulation-ribbon button").first.evaluate("el => getComputedStyle(el).transitionDuration") == "0s"
            assert reduced.locator(".center").bounding_box()["width"] > 400
            reduced.get_by_title("New project", exact=True).click()
            assert reduced.get_by_role("dialog").evaluate("el => getComputedStyle(el).animationName") == "none"
            reduced.keyboard.press("Escape")
            print("PASS reduced motion and narrower workspace", flush=True)
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

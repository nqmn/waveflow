"""Run each Guided Wizard starter through the browser on a local Studio server.

Install Python Playwright and Chromium, then run:
    python tools/studio_wizard_smoke.py
Optionally pass an existing authenticated Studio URL.
"""
import argparse
from pathlib import Path
from threading import Thread
import re

from playwright.sync_api import sync_playwright
from studio_browser_auth import browser_sign_in


CASES = [
    ("Direct link", "Direct", "direct"),
    ("Single RIS beamforming", "Connect", "connect"),
    ("Multi-RIS path analysis", "Paths", "paths"),
    ("RF receive cascade", "Cascade", "cascade"),
    ("CSI forecasting", "Generate dataset", "dataset-generate"),
    ("Canvas Dataset + ML", "Generate dataset", "dataset-generate"),
    ("Native Dataset + ML", "Generate dataset", "dataset-generate"),
    ("Standalone ML Predictor", "Train model", "ml-train"),
    ("ML beamforming", "Train model", "ml-train"),
    ("LiDAR-assisted beamforming", "Run simulation", "lidar"),
    ("Predictive RIS beamforming", "Run simulation", "csi-forecast"),
    ("Johari 2025 SDR replay", "Run simulation", "paper"),
]
REFERENCES = {"lidar": "pass", "csi-forecast": "pass", "paper": "fail"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", help="Existing Studio URL; defaults to a disposable authenticated server")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.screenshots:
        args.screenshots.mkdir(parents=True, exist_ok=True)

    if args.url:
        run_cases(args)
        return
    from werkzeug.serving import make_server
    from studio_browser_auth import create_smoke_app
    server = make_server("127.0.0.1", 0, create_smoke_app())
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        args.url = f"http://127.0.0.1:{server.server_port}/studio/"
        run_cases(args)
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def run_cases(args):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium,
                                     args=["--no-sandbox", "--use-angle=swiftshader"])
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        browser_sign_in(page, args.url)
        page.locator(".react-flow__node").first.wait_for()

        def new():
            page.get_by_title("New project", exact=True).click()
            return page.get_by_role("dialog")

        def act(label, suffix, action=None):
            with page.expect_response(
                lambda r: r.url.endswith(suffix) and r.request.method == "POST",
                timeout=90000,
            ) as result:
                ((page.locator(".simulation-ribbon") if label in ("Direct", "Connect", "Paths", "Cascade") else page)
                 .get_by_role("button", name=label, exact=True).click())
            body = result.value.json()
            assert result.value.ok, (label, body)
            if action:
                assert body["action"] == action, (label, body)
            return body

        original = page.locator(".project-title b").inner_text()
        d = new()
        if args.screenshots:
            page.screenshot(path=args.screenshots / "01-new-project.jpg", quality=85)
        page.keyboard.press("Escape")
        d.wait_for(state="hidden")
        assert page.locator(".project-title b").inner_text() == original
        d = new()
        d.get_by_role("button", name=re.compile("^Reference Templates")).click()
        lib = page.get_by_role("dialog", name="Reference templates")
        lib.get_by_label("Search reference templates").wait_for()
        lib.get_by_role("button", name="Close template library").click()
        d = new()
        d.get_by_role("button", name=re.compile(r"^Blank \/ Advanced")).click()
        assert page.locator(".project-title b").inner_text() == "Untitled project"
        page.get_by_role("button", name="Undo", exact=True).first.click()
        assert page.locator(".project-title b").inner_text() == original

        for i, (title, action_button, action) in enumerate(CASES):
            d = new()
            d.get_by_role("button", name=re.compile("^Guided Wizard")).click()
            if i == 0 and args.screenshots:
                page.screenshot(path=args.screenshots / "02-workflows.jpg", quality=85)
            d.get_by_role("button", name=re.compile("^" + re.escape(title))).click()
            if action not in REFERENCES:
                d.get_by_role("textbox", name="Project name").fill("Wizard: " + title)
                if i == 0:
                    d.get_by_role("textbox", name="Random seed").fill("-1")
                    assert d.get_by_role("button", name="Review").is_disabled()
                d.get_by_role("textbox", name="Random seed").fill("73")
            d.get_by_role("button", name="Review", exact=True).click()
            if action == "dataset-generate" and title == "CSI forecasting" and args.screenshots:
                page.screenshot(path=args.screenshots / "03-review.jpg", quality=85)
            d.get_by_role("button", name="Load reference" if action in REFERENCES
                          else "Create project", exact=True).click()
            d.wait_for(state="hidden")
            if action not in REFERENCES:
                assert page.locator(".project-title b").inner_text() == "Wizard: " + title
            run = act(action_button, "/studio/api/run", "graph-run" if action in REFERENCES else action)
            if action in REFERENCES:
                assert any(out.get("kind") == "research-result" and out.get("value", {}).get("action") == action
                           for node in run["graph"]["nodes"] for out in node["outputs"].values())
            if action == "dataset-generate":
                act("Train model", "/studio/api/run", "ml-train")
            if action == "ml-train" and title == "ML beamforming":
                page.get_by_role("button", name="Use trained model", exact=True).click()
                act("Evaluate ML beam", "/studio/api/run", "ml-beam-evaluate")
            if action in REFERENCES:
                report = act("Validate results", "/studio/api/templates/validate")
                assert not report["modified"] and report["status"] == REFERENCES[action]
            print(f"PASS {title}", flush=True)

        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        browser_sign_in(mobile, args.url)
        mobile.get_by_title("New project", exact=True).click()
        md = mobile.get_by_role("dialog")
        md.get_by_role("button", name=re.compile("^Guided Wizard")).click()
        md.get_by_role("button", name=re.compile("^Johari 2025")).click()
        box = md.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= 390
        md.get_by_role("button", name="Close new project").click()
        md.wait_for(state="hidden")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    main()

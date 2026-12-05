"""Optional browser integration for the reverse-proxy mount contract.

Run after installing the web extra and Playwright, e.g.:
    PYTHONPATH=. python tools/studio_mount_smoke.py --chromium /usr/bin/chromium
The in-process test proxy strips /waveflow before forwarding, as Apache does.
No Apache configuration or production server is modified.
"""
import argparse
import os
import re
from threading import Thread

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server
from werkzeug.wrappers import Response

from studio_browser_auth import create_smoke_app, browser_sign_in
from controller import RISController
from core import RISNetwork


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    prefix = "/waveflow"
    os.environ["WAVEFLOW_URL_PREFIX"] = prefix
    net = RISNetwork(enable_messaging=False)
    controller = RISController(net, net.environment)
    net.set_controller(controller)
    app = create_smoke_app(net, controller)

    def proxy(environ, start_response):
        path = environ["PATH_INFO"]
        if not path.startswith(prefix + "/"):
            return Response(status=404)(environ, start_response)
        environ["PATH_INFO"] = path[len(prefix):]
        return app(environ, start_response)

    server = make_server("127.0.0.1", 0, proxy, threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    url = origin + prefix
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"],
            )
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            # Do not rely on public CDNs for the legacy API/navigation smoke.
            page.route("**/*", lambda route: route.continue_() if
                       route.request.url.startswith(origin) else route.abort())
            errors, escaped = [], []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("request", lambda r: escaped.append(r.url)
                    if r.url.startswith(origin) and not r.url.startswith(url + "/")
                    else None)
            browser_sign_in(page, url + "/")
            assert page.url == url + "/studio/"
            page.locator(".react-flow__node").first.wait_for()
            print("PASS prefixed root and Studio bundle", flush=True)

            with page.expect_response(lambda r: r.url == url + "/studio/api/run") as run:
                page.locator(".simulation-ribbon").get_by_role("button", name="Connect", exact=True).click()
            assert run.value.ok, run.value.text()
            assert "snr_dB" in run.value.json()["result"]
            print("PASS prefixed simulation API", flush=True)

            page.get_by_title("New project", exact=True).click()
            with page.expect_response(lambda r: r.url == url + "/studio/api/templates") as catalog:
                page.get_by_role("dialog").get_by_role("button", name=re.compile("^Reference Templates")).click()
            assert catalog.value.ok and catalog.value.json()["templates"]
            lib = page.get_by_role("dialog", name="Reference templates")
            lib.get_by_role("button", name="Load template").wait_for()
            lib.get_by_role("button", name="Close template library").click()
            print("PASS prefixed reference API", flush=True)

            with page.expect_response(lambda r: r.url.startswith(url + "/static/studio/assets/Scene3D-")) as chunk:
                page.locator(".workspace-tabs").get_by_role("button", name="Scene 3D", exact=True).click()
            assert chunk.value.ok
            page.locator(".canvas-area canvas").wait_for()
            print("PASS prefixed lazy 3D chunk", flush=True)

            with page.expect_response(lambda r: r.url == url + "/api/nodes") as nodes:
                page.get_by_role("link", name="Classic ↗").click()
            assert page.url == url + "/classic/"
            assert nodes.value.ok and "nodes" in nodes.value.json()
            # The formerly CDN-powered controls now use a bundled stylesheet
            # and explicit DOM listeners under a same-origin script CSP.
            page.get_by_role("button", name="Manual", exact=True).click()
            assert page.locator("#content-manual").is_visible()
            page.get_by_role("button", name="Visual", exact=True).click()
            assert page.locator("#content-visual").is_visible()
            print("PASS prefixed Classic route, local controls and API", flush=True)
            assert not errors, errors
            assert not escaped, escaped
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

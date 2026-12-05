"""Real browser check of required sign-in, access administration and session revocation."""
import argparse
import secrets
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from studio_browser_auth import create_smoke_app, browser_sign_in, EMAIL, PASSWORD


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", action="store_true")
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[1] / "docs/studio/access"
    if args.screenshots:
        output.mkdir(parents=True, exist_ok=True)
    server = make_server("127.0.0.1", 0, create_smoke_app(), threaded=True)
    Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_port}"
    url = origin + "/studio/"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=args.chromium,
                args=["--no-sandbox", "--enable-unsafe-swiftshader", "--use-angle=swiftshader"])
            admin = browser.new_page(viewport={"width": 1440, "height": 900})
            errors = []
            admin.on("pageerror", lambda exc: errors.append(str(exc)))
            admin.goto(url)
            expect(admin).to_have_url(origin + "/login")
            expect(admin.get_by_role("heading", name="Welcome back.")).to_be_visible()

            def shot(page, name):
                if args.screenshots:
                    page.screenshot(path=str(output / (name + ".jpg")), quality=88, animations="disabled")
                print("PASS", name, flush=True)

            assert admin.request.get(origin + "/studio/api/templates").status == 401
            shot(admin, "01-login")
            browser_sign_in(admin, url)
            expect(admin.get_by_role("link", name="Admin access")).to_be_visible()
            with admin.expect_response(lambda r: r.url.endswith("/studio/api/run")) as response:
                admin.locator(".simulation-ribbon").get_by_role("button", name="Connect", exact=True).click()
            assert response.value.ok and "snr_dB" in response.value.json()["result"]
            admin.get_by_role("link", name="Admin access").click()
            expect(admin.get_by_role("heading", name="Access management")).to_be_visible()

            def add(email, password):
                admin.get_by_label("Email address").fill(email)
                admin.get_by_label("Initial password").fill(password)
                admin.get_by_role("button", name="Add account").click()
                expect(admin.get_by_role("status")).to_have_text("Account created.")
                return admin.locator("tr").filter(has_text=email)

            user_email = "researcher@waveflow.test"
            old_password, new_password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
            row = add(user_email, old_password)
            disabled = add("visiting@waveflow.test", secrets.token_urlsafe(24))
            disabled.get_by_role("button", name="Disable").click()
            expect(disabled.get_by_text("Disabled", exact=True)).to_be_visible()
            shot(admin, "02-admin-directory")

            user = browser.new_page(viewport={"width": 1440, "height": 900})
            user.on("pageerror", lambda exc: errors.append(str(exc)))
            browser_sign_in(user, url, user_email, old_password)
            expect(user.get_by_role("link", name="Admin access")).to_have_count(0)
            assert user.request.get(origin + "/admin/access").status == 403
            expect(user.get_by_role("button", name="Sign out")).to_be_visible()
            shot(user, "03-user-workspace")

            row.get_by_text("Reset password", exact=True).click()
            expect(row.get_by_label("New password")).to_be_visible()
            shot(admin, "04-reset-password")
            row.get_by_label("New password").fill(new_password)
            row.get_by_role("button", name="Set password").click()
            expect(admin.get_by_role("status")).to_contain_text("sessions have been revoked")
            assert user.request.get(origin + "/studio/api/templates").status == 401
            user.goto(url)
            expect(user).to_have_url(origin + "/login")
            user.get_by_label("Email address").fill(user_email)
            user.get_by_label("Password", exact=True).fill(old_password)
            user.get_by_role("button", name="Sign in").click()
            expect(user.get_by_role("alert")).to_contain_text("Invalid email or password")
            browser_sign_in(user, url, user_email, new_password)
            row.get_by_role("button", name="Disable").click()
            expect(row.get_by_text("Disabled", exact=True)).to_be_visible()
            assert user.request.get(origin + "/studio/api/templates").status == 401
            row.get_by_role("button", name="Enable").click()
            browser_sign_in(user, url, user_email, new_password)
            user.get_by_role("button", name="Sign out").click()
            expect(user).to_have_url(origin + "/login")
            assert user.request.get(origin + "/studio/api/templates").status == 401
            print("PASS admin-only reset, disable/enable, sign out and immediate session revocation", flush=True)

            mobile = browser.new_page(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
            mobile.goto(url)
            expect(mobile.get_by_role("button", name="Sign in")).to_be_visible()
            assert mobile.evaluate("document.documentElement.scrollWidth === window.innerWidth")
            assert mobile.locator(".login-shell").evaluate("el => getComputedStyle(el).animationName") == "none"
            shot(mobile, "05-mobile-login")
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()

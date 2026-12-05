"""Disposable authenticated browser fixtures, never an application bypass."""
import getpass
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import create_app
from app.auth import AuthStore

EMAIL = "admin@waveflow.test"
PASSWORD = secrets.token_urlsafe(24)
_temp = None
_store = None
_external_credentials = None


def create_smoke_app(*args, **kwargs):
    global _temp, _store
    if _store is None:
        _temp = TemporaryDirectory(prefix="waveflow-browser-smoke-")
        _store = AuthStore.bootstrap(Path(_temp.name) / "access.sqlite3", EMAIL, PASSWORD)
    with patch.dict(os.environ, {
        "WAVEFLOW_AUTH_DB": str(_store.path), "WAVEFLOW_AUTH_SECURE_COOKIE": "0",
    }):
        return create_app(*args, **kwargs)


def browser_sign_in(page, url, email=None, password=None):
    """Follow the actual login form; for an external test server prompt once."""
    global _external_credentials
    page.goto(url)
    form = page.locator(".login-form")
    if not form.count():
        return
    if email is None:
        if _store is not None:
            email, password = EMAIL, PASSWORD
        else:
            if _external_credentials is None:
                _external_credentials = (
                    os.environ.get("WAVEFLOW_SMOKE_EMAIL") or input("Smoke-test account email: "),
                    os.environ.get("WAVEFLOW_SMOKE_PASSWORD") or getpass.getpass("Smoke-test account password: "),
                )
            email, password = _external_credentials
    form.get_by_label("Email address").fill(email)
    form.get_by_label("Password", exact=True).fill(password)
    form.get_by_role("button", name="Sign in").click()
    page.locator(".studio").wait_for()

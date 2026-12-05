"""Authenticate existing functional API tests against a disposable real database."""
import os
import re
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import create_app
from app.auth import AuthStore

EMAIL = "api-test@example.test"
PASSWORD = secrets.token_urlsafe(24)
_temp = None
_store = None


def test_app(*args, **kwargs):
    global _temp, _store
    if _store is None:
        _temp = TemporaryDirectory(prefix="waveflow-api-tests-")
        _store = AuthStore.bootstrap(Path(_temp.name) / "access.sqlite3", EMAIL, PASSWORD)
    # Reset only the disposable test database's rate counters between cases.
    with _store.connect() as db:
        db.execute("DELETE FROM attempts")
    with patch.dict(os.environ, {
        "WAVEFLOW_AUTH_DB": str(_store.path), "WAVEFLOW_AUTH_SECURE_COOKIE": "0",
    }):
        return create_app(*args, **kwargs)


# Imported helpers must not be collected as standalone tests.
test_app.__test__ = False


def login(client, prefix=""):
    response = client.get(prefix + "/login")
    assert response.status_code == 200
    token = re.search(r'name="csrf" value="([^"]+)"', response.get_data(as_text=True))[1]
    response = client.post(prefix + "/login", data={
        "email": EMAIL, "password": PASSWORD, "csrf": token,
    })
    assert response.status_code == 303, response.get_data(as_text=True)
    page = client.get(prefix + "/studio/")
    assert page.status_code == 200
    return re.search(r'name="waveflow-csrf" content="([^"]+)"', page.get_data(as_text=True))[1]


def signed_client(app):
    client = app.test_client()
    csrf = login(client)
    client.environ_base["HTTP_X_WAVEFLOW_CSRF"] = csrf
    return client

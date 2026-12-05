"""End-to-end access control for required login and administrator-only account management."""
import re
import secrets
import time

import pytest

pytest.importorskip("flask")
from app import create_app
from app.auth import AuthStore, require_secure_bind

ADMIN = "admin@example.test"
USER = "researcher@example.test"
OLD = "test-" + secrets.token_urlsafe(18)
NEW = "test-" + secrets.token_urlsafe(18)


@pytest.fixture
def configured(tmp_path, monkeypatch):
    path = tmp_path / "access.sqlite3"
    auth = AuthStore.bootstrap(path, ADMIN, OLD)
    monkeypatch.setenv("WAVEFLOW_AUTH_DB", str(path))
    monkeypatch.setenv("WAVEFLOW_AUTH_SECURE_COOKIE", "0")
    monkeypatch.delenv("WAVEFLOW_URL_PREFIX", raising=False)
    app = create_app()
    app.testing = True
    return app, auth


def sign_in(client, email=ADMIN, password=OLD):
    form = client.get("/login")
    token = re.search(r'name="csrf" value="([^"]+)"', form.get_data(as_text=True))[1]
    return client.post("/login", data={"email": email, "password": password, "csrf": token})


def csrf(client):
    with client.session_transaction() as session:
        return session["csrf"]


def api(client, path="/studio/api/templates"):
    return client.get(path, headers={"X-WaveFlow-CSRF": csrf(client)})


def action(client, action, **data):
    return client.post("/admin/access", data={"action": action, **data, "csrf": csrf(client)})


def add_user(client):
    assert action(client, "add", email=USER, password=OLD).status_code == 303


def test_missing_or_empty_database_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setenv("WAVEFLOW_AUTH_DB", str(tmp_path / "missing.sqlite3"))
    with pytest.raises(ValueError, match="requires a bootstrapped"):
        create_app()
    monkeypatch.setenv("WAVEFLOW_AUTH_DB", "")
    with pytest.raises(ValueError, match="cannot be empty"):
        create_app()


def test_database_private_and_no_overwrite(configured):
    app, auth = configured
    assert auth.path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        AuthStore.bootstrap(auth.path, "other@example.test", NEW)
    with auth.connect() as db:
        row = db.execute("SELECT password_hash FROM users").fetchone()
        assert row[0].startswith("pbkdf2:sha256:600000$")
        assert OLD not in row[0]
    assert OLD.encode() not in auth.path.read_bytes()


def test_all_pages_and_apis_require_signin(configured):
    app, _ = configured
    c = app.test_client()
    for url in ("/", "/studio", "/studio/", "/classic/", "/admin/access"):
        assert c.get(url).location == "/login"
    for url in ("/studio/api/templates", "/api/nodes", "/api/config", "/api/connect"):
        assert c.get(url).status_code == 401
    assert c.post("/studio/api/run", json={}).status_code == 401
    assert c.get("/static/studio/index.html").location == "/studio/"
    assert c.get("/static/access.css").status_code == 200
    login = c.get("/login")
    assert login.status_code == 200
    assert "no-store" in login.headers["Cache-Control"]
    assert "frame-ancestors 'none'" in login.headers["Content-Security-Policy"]
    assert "register" not in login.get_data(as_text=True).lower()
    assert "forgot password" not in login.get_data(as_text=True).lower()


def test_signin_csrf_generic_invalid_and_normalized_email(configured):
    app, _ = configured
    c = app.test_client()
    assert c.post("/login", data={"email": ADMIN, "password": OLD}).status_code == 403
    incorrect = sign_in(c, ADMIN, "wrong").get_data(as_text=True)
    unknown = sign_in(c, "unknown@example.test", "wrong").get_data(as_text=True)
    assert "Invalid email or password, or access is unavailable." in incorrect
    assert "Invalid email or password, or access is unavailable." in unknown
    result = sign_in(c, ADMIN.upper())
    assert result.status_code == 303 and result.location == "/studio/"
    assert c.get("/studio/").status_code == 200
    assert api(c).status_code == 200
    assert c.get("/studio/api/templates").status_code == 403
    assert c.get("/api/connect", headers={"X-WaveFlow-CSRF": "invalid"}).status_code == 403
    assert c.post("/studio/api/cli", json={"command": "help"}, headers={"X-WaveFlow-CSRF": csrf(c)}).status_code == 200


def test_admin_directory_and_user_cannot_elevate(configured):
    app, auth = configured
    admin = app.test_client()
    assert sign_in(admin).status_code == 303
    add_user(admin)
    assert USER in admin.get("/admin/access").get_data(as_text=True)
    assert action(admin, "add", email=USER.upper(), password=NEW).status_code == 303
    assert "already exists" in admin.get("/admin/access").get_data(as_text=True)
    assert len(auth.users()) == 2
    user = app.test_client()
    assert sign_in(user, USER).status_code == 303
    assert api(user).status_code == 200
    assert user.get("/admin/access").status_code == 403
    assert action(user, "add", email="attacker@example.test", password=NEW).status_code == 403
    assert action(user, "reset", user_id=auth.users()[0]["id"], password=NEW).status_code == 403
    assert user.get("/register").status_code == 404
    assert user.get("/reset-password").status_code == 404
    assert user.post("/admin/access", data={"action":"add","email":"bad@example.test","password":NEW}).status_code == 403


def test_disable_enable_and_reset_revokes_all_sessions(configured):
    app, auth = configured
    admin = app.test_client()
    assert sign_in(admin).status_code == 303
    add_user(admin)
    uid = next(u["id"] for u in auth.users() if u["email"] == USER)
    first, second = app.test_client(), app.test_client()
    assert sign_in(first, USER).status_code == 303
    assert sign_in(second, USER).status_code == 303
    assert action(admin, "disable", user_id=uid).status_code == 303
    assert first.get("/studio/").location == "/login"
    assert second.get("/studio/api/templates").status_code == 401
    assert sign_in(first, USER).status_code == 401
    assert action(admin, "enable", user_id=uid).status_code == 303
    assert sign_in(first, USER).status_code == 303
    assert sign_in(second, USER).status_code == 303
    assert action(admin, "reset", user_id=uid, password=NEW).status_code == 303
    assert first.get("/studio/api/templates").status_code == 401
    assert second.get("/studio/").location == "/login"
    assert sign_in(first, USER, OLD).status_code == 401
    assert sign_in(first, USER, NEW).status_code == 303


def test_admin_cannot_disable_self_and_can_reset_self(configured):
    app, auth = configured
    admin = app.test_client()
    assert sign_in(admin).status_code == 303
    uid = auth.users()[0]["id"]
    assert action(admin, "disable", user_id=uid).status_code == 303
    assert "cannot be disabled" in admin.get("/admin/access").get_data(as_text=True)
    assert auth.users()[0]["enabled"]
    assert action(admin, "reset", user_id=uid, password=NEW).location == "/login"
    assert admin.get("/studio/").location == "/login"
    assert sign_in(admin, ADMIN, OLD).status_code == 401
    assert sign_in(admin, ADMIN, NEW).status_code == 303


def test_logout_revokes_cookie_replay_and_expiry(configured):
    app, auth = configured
    c = app.test_client()
    assert sign_in(c).status_code == 303
    old_cookie = c.get_cookie("waveflow_session").value
    assert c.post("/logout", data={"csrf": "wrong"}).status_code == 403
    assert c.post("/logout", data={"csrf": csrf(c)}).location == "/login"
    replay = app.test_client()
    replay.set_cookie("waveflow_session", old_cookie)
    assert replay.get("/studio/").location == "/login"
    assert sign_in(c).status_code == 303
    with auth.connect() as db:
        db.execute("UPDATE sessions SET expires_at=?", (int(time.time()) - 1,))
    assert c.get("/studio/api/templates").status_code == 401


def test_login_rate_limit_persists_across_apps(configured):
    app, _ = configured
    c = app.test_client()
    for _ in range(6):
        assert sign_in(c, ADMIN, "wrong").status_code == 401
    assert sign_in(c, ADMIN).status_code == 429
    new_client = create_app().test_client()
    assert sign_in(new_client, ADMIN).status_code == 429


def test_secure_mount_configuration(configured, monkeypatch):
    monkeypatch.setenv("WAVEFLOW_URL_PREFIX", "/waveflow")
    monkeypatch.setenv("WAVEFLOW_AUTH_SECURE_COOKIE", "1")
    app = create_app()
    c = app.test_client()
    response = c.get("/login")
    cookie = response.headers["Set-Cookie"]
    assert all(part in cookie for part in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/waveflow"))
    assert 'action="/waveflow/login"' in response.get_data(as_text=True)
    assert c.get("/studio/").location == "/waveflow/login"
    assert c.get("/studio/api/templates").status_code == 401
    monkeypatch.setenv("WAVEFLOW_AUTH_SECURE_COOKIE", "0")
    with pytest.raises(SystemExit):
        require_secure_bind("127.0.0.1")
    monkeypatch.delenv("WAVEFLOW_URL_PREFIX")
    with pytest.raises(SystemExit):
        require_secure_bind("0.0.0.0")


def test_auth_survives_restart_and_rejects_forged_session(configured):
    app, _ = configured
    c = app.test_client()
    assert sign_in(c).status_code == 303
    cookie = c.get_cookie("waveflow_session").value
    restarted = create_app().test_client()
    restarted.set_cookie("waveflow_session", cookie)
    assert restarted.get("/studio/").status_code == 200
    restarted.set_cookie("waveflow_session", cookie + "forged")
    assert restarted.get("/studio/").location == "/login"


def test_password_policy_and_no_admin_form_forgery(configured):
    app, auth = configured
    admin = app.test_client()
    assert sign_in(admin).status_code == 303
    assert action(admin, "add", email="invalid", password=OLD).status_code == 303
    assert "valid email" in admin.get("/admin/access").get_data(as_text=True)
    assert action(admin, "add", email=USER, password="short").status_code == 303
    assert "12–128" in admin.get("/admin/access").get_data(as_text=True)
    assert admin.post("/admin/access", data={"action":"add","email":USER,"password":OLD}).status_code == 403
    assert len(auth.users()) == 1


def test_browser_surfaces_no_remote_script_and_form_limits(configured):
    app, _ = configured
    client = app.test_client()
    assert client.post("/login", json={"email": ADMIN, "password": OLD}).status_code == 415
    assert client.post("/login", data={"password": "x" * 17000}).status_code == 413
    assert sign_in(client).status_code == 303
    for path in ("/studio/", "/classic/"):
        response = client.get(path)
        assert response.status_code == 200
        csp = response.headers["Content-Security-Policy"]
        assert "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
        assert "cdn.tailwindcss.com" not in response.get_data(as_text=True)
        assert "no-store" in response.headers["Cache-Control"]
    assert client.get("/static/classic.css").status_code == 200


def test_refuses_public_permissions_and_symlink(configured, tmp_path):
    _, auth = configured
    auth.path.chmod(0o644)
    with pytest.raises(ValueError, match="mode 0600"):
        AuthStore(auth.path)
    auth.path.chmod(0o600)
    alias = tmp_path / "alias.sqlite3"
    alias.symlink_to(auth.path)
    with pytest.raises(ValueError, match="not a symlink"):
        AuthStore(alias)

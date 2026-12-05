"""Required, database-backed web access control for trusted WaveFlow users.

WAVEFLOW_AUTH_DB overrides the default local database path. No public account
creation or password recovery routes exist. CLI/bootstrap is an OS-admin action.
"""
import argparse
from contextlib import contextmanager
from datetime import timedelta
import getpass
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import stat
import time
from pathlib import Path

from flask import (
    Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template,
    request, session, url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

SESSION_SECONDS = 8 * 60 * 60
PASSWORD_METHOD = "pbkdf2:sha256:600000"
EMAIL_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
bp = Blueprint("auth", __name__)


def normalize_email(value):
    email = str(value or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.fullmatch(email):
        raise ValueError("Enter a valid email address.")
    return email


def password_hash(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("Password must contain 12–128 characters.")
    return generate_password_hash(password, method=PASSWORD_METHOD)


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class AuthStore:
    def __init__(self, path):
        self.path = Path(os.path.abspath(os.path.expanduser(str(path))))
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Auth database must be a regular file, not a symlink.")
        if os.name == "posix" and (stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid()):
            raise ValueError("Auth database must be owned by the service user with mode 0600.")

    @contextmanager
    def connect(self):
        # mode=rw refuses to silently create a database when configuration is wrong.
        conn = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            with conn:
                yield conn
        finally:
            conn.close()

    @classmethod
    def bootstrap(cls, path, email, password):
        email, encoded = normalize_email(email), password_hash(password)
        path = Path(os.path.abspath(os.path.expanduser(str(path))))
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        store = cls(path)
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','user')),
                    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
                    created_at INTEGER NOT NULL, last_login INTEGER
                );
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX sessions_user ON sessions(user_id);
                CREATE TABLE attempts (
                    key TEXT PRIMARY KEY, count INTEGER NOT NULL, expires_at INTEGER NOT NULL
                );
            """)
            db.execute("INSERT INTO settings VALUES ('session_secret', ?)", (secrets.token_hex(32),))
            db.execute(
                "INSERT INTO users(email,password_hash,role,created_at) VALUES (?,?,'admin',?)",
                (email, encoded, int(time.time())),
            )
        return store

    def secret(self):
        with self.connect() as db:
            secret = db.execute("SELECT value FROM settings WHERE key='session_secret'").fetchone()
            admin = db.execute("SELECT 1 FROM users WHERE role='admin' AND enabled=1").fetchone()
            # Check essential tables at startup; do not fall back to open access.
            db.execute("SELECT token_hash, user_id, expires_at FROM sessions LIMIT 1")
            db.execute("SELECT key, count, expires_at FROM attempts LIMIT 1")
            if not secret or len(secret["value"]) != 64 or not admin:
                raise ValueError("Auth database is not bootstrapped with an active administrator.")
            return secret["value"]

    def users(self):
        with self.connect() as db:
            return db.execute(
                "SELECT id,email,role,enabled,created_at,last_login FROM users ORDER BY role,email"
            ).fetchall()

    def add_user(self, email, password):
        email, encoded = normalize_email(email), password_hash(password)
        try:
            with self.connect() as db:
                db.execute(
                    "INSERT INTO users(email,password_hash,role,created_at) VALUES (?,?,'user',?)",
                    (email, encoded, int(time.time())),
                )
        except sqlite3.IntegrityError:
            raise ValueError("An account with this email already exists.") from None

    def set_enabled(self, user_id, enabled):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user = db.execute("SELECT role,email FROM users WHERE id=?", (user_id,)).fetchone()
            if not user or user["role"] == "admin":
                raise ValueError("Administrator access cannot be disabled here.")
            db.execute("UPDATE users SET enabled=? WHERE id=?", (int(enabled), user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            db.execute("DELETE FROM attempts WHERE key=?", ("email:" + digest(user["email"]),))

    def reset_password(self, user_id, password):
        encoded = password_hash(password)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user = db.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
            if not user:
                raise ValueError("Account not found.")
            db.execute("UPDATE users SET password_hash=? WHERE id=?", (encoded, user_id))
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            db.execute("DELETE FROM attempts WHERE key=?", ("email:" + digest(user["email"]),))

    def _reserve_attempt(self, email):
        """Bound expensive hash attempts, including nonexistent accounts.

        A global budget avoids trusting spoofable forwarded IPs behind Apache.
        Both budgets are persisted, atomic and cleaned after expiry.
        """
        now = int(time.time())
        keys = (("global", 120, 60), ("email:" + digest(email), 6, 600))
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM attempts WHERE expires_at<=?", (now,))
            for key, limit, _ in keys:
                row = db.execute("SELECT count FROM attempts WHERE key=?", (key,)).fetchone()
                if row and row["count"] >= limit:
                    return False
            for key, _, window in keys:
                db.execute(
                    "INSERT INTO attempts VALUES (?,1,?) "
                    "ON CONFLICT(key) DO UPDATE SET count=count+1", (key, now + window)
                )
            return True

    def authenticate(self, email, password, dummy_hash):
        try:
            email = normalize_email(email)
        except ValueError:
            # Do not let malformed account identifiers bypass the global budget.
            email = "invalid"
        if not self._reserve_attempt(email):
            return None, True
        with self.connect() as db:
            user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        candidate = password if isinstance(password, str) and len(password) <= 128 else ""
        valid = check_password_hash(user["password_hash"] if user else dummy_hash, candidate)
        if not user or not user["enabled"] or not valid:
            return None, False
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            fresh = db.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
            if not fresh or not fresh["enabled"] or fresh["password_hash"] != user["password_hash"]:
                return None, False
            db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            db.execute("INSERT INTO sessions VALUES (?,?,?)", (digest(token), user["id"], now + SESSION_SECONDS))
            db.execute("UPDATE users SET last_login=? WHERE id=?", (now, user["id"]))
            db.execute("DELETE FROM attempts WHERE key=?", ("email:" + digest(email),))
        return token, False

    def current_user(self, token):
        if not isinstance(token, str) or len(token) != 43:
            return None
        with self.connect() as db:
            return db.execute(
                "SELECT u.id,u.email,u.role FROM users u JOIN sessions s ON u.id=s.user_id "
                "WHERE s.token_hash=? AND s.expires_at>? AND u.enabled=1",
                (digest(token), int(time.time())),
            ).fetchone()

    def logout(self, token):
        if isinstance(token, str):
            with self.connect() as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(token),))


def store():
    return current_app.extensions["waveflow_auth"]


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def verify_csrf(token):
    expected = session.get("csrf")
    if not isinstance(token, str) or not isinstance(expected, str):
        return False
    # Compare bytes rather than str: untrusted Unicode must not raise TypeError.
    return hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))


def database_path():
    path = os.environ.get("WAVEFLOW_AUTH_DB", str(Path.home() / ".waveflow" / "access.sqlite3"))
    if not path.strip():
        raise ValueError("WAVEFLOW_AUTH_DB cannot be empty.")
    return path


def require_secure_bind(host):
    """Only explicit local loopback HTTP development may use non-Secure cookies."""
    if (host not in ("127.0.0.1", "::1", "localhost") or os.environ.get("WAVEFLOW_URL_PREFIX", "").strip("/")) and os.environ.get("WAVEFLOW_AUTH_SECURE_COOKIE", "1") != "1":
        raise SystemExit("Mounted or network web serving requires secure cookies and HTTPS.")


def init_auth(app):
    path = database_path()
    try:
        auth = AuthStore(path)
    except FileNotFoundError as exc:
        raise ValueError(
            "WaveFlow requires a bootstrapped access database. "
            "Run python -m app.auth bootstrap --db " + str(path)
        ) from exc
    secure_cookie = os.environ.get("WAVEFLOW_AUTH_SECURE_COOKIE", "1")
    if secure_cookie not in ("0", "1"):
        raise ValueError("WAVEFLOW_AUTH_SECURE_COOKIE must be 0 or 1.")
    app.config.update(
        SECRET_KEY=auth.secret(),
        SESSION_COOKIE_NAME="waveflow_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=secure_cookie == "1",
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_PATH=app.config.get("APPLICATION_ROOT") or "/",
        SESSION_REFRESH_EACH_REQUEST=False,
        PERMANENT_SESSION_LIFETIME=timedelta(seconds=SESSION_SECONDS),
    )
    app.extensions["waveflow_auth"] = auth
    app.extensions["waveflow_dummy_hash"] = password_hash(secrets.token_hex(24))
    app.register_blueprint(bp)

    @app.before_request
    def enforce_access():
        # Static bundles contain no private state and are needed for login UI.
        if request.endpoint == "static":
            if request.view_args and request.view_args.get("filename", "").lower().endswith(".html"):
                return redirect(url_for("web.studio_index"))
            return None
        if request.blueprint == "auth" and request.method == "POST":
            if request.content_length is None:
                abort(411)
            if request.content_length > 16_384:
                abort(413)
            if request.mimetype != "application/x-www-form-urlencoded":
                abort(415)
        g.waveflow_user = auth.current_user(session.get("sid"))
        if request.endpoint == "auth.login":
            return None
        is_api = request.path.startswith(("/studio/api/", "/api/"))
        if g.waveflow_user is None:
            session.clear()
            if is_api:
                return jsonify(error="Session expired or sign-in required."), 401
            return redirect(url_for("auth.login"))
        # Legacy GET calls may mutate the shared simulator. Require the token for
        # every API call, not just POST, and for all browser state mutations.
        if is_api:
            if not verify_csrf(request.headers.get("X-WaveFlow-CSRF")):
                return jsonify(error="Invalid request verification token."), 403
        elif request.method not in ("GET", "HEAD", "OPTIONS"):
            if not verify_csrf(request.form.get("csrf")):
                abort(403)
        return None

    @app.after_request
    def secure_response(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
        if request.blueprint == "auth" and response.mimetype == "text/html":
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'self'; img-src 'self'; "
                "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
            )
        elif request.blueprint == "web" and response.mimetype == "text/html":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
                "worker-src 'self' blob:; object-src 'none'; base-uri 'self'; "
                "form-action 'self'; frame-ancestors 'none'"
            )
        return response


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.waveflow_user is not None:
        return redirect(url_for("web.studio_index"))
    error = None
    status = 200
    if request.method == "POST":
        if not verify_csrf(request.form.get("csrf")):
            abort(403)
        token, limited = store().authenticate(
            request.form.get("email"), request.form.get("password"),
            current_app.extensions["waveflow_dummy_hash"],
        )
        if token:
            session.clear()
            session["sid"] = token
            session.permanent = True
            csrf_token()
            return redirect(url_for("web.studio_index"), code=303)
        if limited:
            error, status = "Too many sign-in attempts. Please try again later.", 429
        else:
            error, status = "Invalid email or password, or access is unavailable.", 401
    return render_template("login.html", csrf=csrf_token(), error=error), status


@bp.post("/logout")
def logout():
    store().logout(session.get("sid"))
    session.clear()
    return redirect(url_for("auth.login"), code=303)


@bp.route("/admin/access", methods=["GET", "POST"])
def admin_access():
    if g.waveflow_user["role"] != "admin":
        abort(403)
    if request.method == "POST":
        try:
            action = request.form.get("action")
            if action == "add":
                store().add_user(request.form.get("email"), request.form.get("password"))
                flash("Account created.", "success")
            elif action in ("enable", "disable", "reset"):
                user_id = int(request.form.get("user_id", ""))
                if action == "reset":
                    store().reset_password(user_id, request.form.get("password"))
                    if user_id == g.waveflow_user["id"]:
                        session.clear()
                        return redirect(url_for("auth.login"), code=303)
                    flash("Password reset. Existing sessions have been revoked.", "success")
                else:
                    store().set_enabled(user_id, action == "enable")
                    flash("Access enabled." if action == "enable" else "Access disabled. Existing sessions have been revoked.", "success")
            else:
                abort(400)
        except (ValueError, TypeError) as exc:
            flash(str(exc), "error")
        return redirect(url_for("auth.admin_access"), code=303)
    users = store().users()
    return render_template(
        "access.html", csrf=csrf_token(), user=g.waveflow_user, users=users,
        active=sum(u["enabled"] for u in users),
    )


def main():
    parser = argparse.ArgumentParser(description="WaveFlow access administration (local OS account only)")
    parser.add_argument("command", choices=("bootstrap", "check", "reset-admin"))
    parser.add_argument("--db", required=True)
    parser.add_argument("--email")
    args = parser.parse_args()
    try:
        if args.command == "check":
            AuthStore(args.db).secret()
            print("WaveFlow access database: ready.")
            return
        if not os.isatty(0):
            raise ValueError("Use an interactive terminal for password entry.")
        email = normalize_email(args.email or input("Administrator email: "))
        first = getpass.getpass("Administrator password (12–128 characters): ")
        second = getpass.getpass("Confirm password: ")
        if first != second:
            raise ValueError("Passwords do not match.")
        if args.command == "bootstrap":
            AuthStore.bootstrap(args.db, email, first)
            print("Administrator created.")
        else:
            auth = AuthStore(args.db)
            admin = next((u for u in auth.users() if u["role"] == "admin" and u["email"] == email), None)
            if not admin:
                raise ValueError("Administrator not found.")
            auth.reset_password(admin["id"], first)
            print("Administrator password reset; sessions revoked.")
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.exit(1, "WaveFlow access: %s\n" % exc)


if __name__ == "__main__":
    main()

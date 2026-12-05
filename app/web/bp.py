"""Web interface blueprint with HTML routes."""

from pathlib import Path

from flask import Blueprint, Response, current_app, redirect, request, url_for
from markupsafe import escape
from .templates import INDEX_HTML

bp = Blueprint("web", __name__)


def _prefix_meta():
    """Expose the trusted WSGI mount to the static browser code."""
    return f'<meta name="waveflow-url-prefix" content="{escape(request.script_root)}">'


@bp.route("/")
def index():
    """Keep the local legacy landing page but prefer Studio on a mounted server."""
    if request.script_root:
        return redirect(url_for("web.studio_index"))
    return classic()


@bp.route("/classic/")
def classic():
    """Serve the original GUI on either deployment."""
    html = INDEX_HTML.replace("<head>", "<head>\n" + _prefix_meta(), 1)
    html = html.replace('src="/static/app.js"', f'src="{escape(url_for("static", filename="app.js"))}"')
    return Response(html, mimetype="text/html")


@bp.route("/studio")
@bp.route("/studio/")
def studio_index():
    """Serve one bundled Studio build at root or at a reverse-proxy mount."""
    path = Path(current_app.static_folder) / "studio" / "index.html"
    if not path.is_file():
        return Response("Studio frontend not built. See docs/STUDIO.md.", status=503)
    # Vite uses relative asset paths so both the initial bundle and its lazy
    # chunks work for any mount. Resolve those paths against the static folder,
    # not against the page route. Browser API paths use the explicit meta tag.
    base = escape(url_for("static", filename="studio/"))
    html = path.read_text(encoding="utf-8").replace(
        "<head>", f'<head><base href="{base}">{_prefix_meta()}', 1
    )
    response = Response(html, mimetype="text/html")
    response.headers["Cache-Control"] = "no-cache"
    return response

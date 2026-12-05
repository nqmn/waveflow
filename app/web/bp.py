"""Web interface blueprint with HTML routes"""

from pathlib import Path

from flask import Blueprint, Response, current_app, send_from_directory
from .templates import INDEX_HTML

bp = Blueprint('web', __name__)


@bp.route('/')
def index():
    """Serve main web interface"""
    return Response(INDEX_HTML, mimetype='text/html')


@bp.route('/studio')
@bp.route('/studio/')
def studio_index():
    """Serve the bundled WaveFlow Studio frontend without changing legacy GUI."""
    directory = Path(current_app.static_folder) / "studio"
    if not (directory / "index.html").is_file():
        return Response("Studio frontend not built. See docs/STUDIO.md.", status=503)
    return send_from_directory(directory, "index.html")

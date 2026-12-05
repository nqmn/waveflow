"""
Flask application factory for RISNet web interface
"""

import os
import re

from flask import Flask


def create_app(net=None, controller=None, state_manager=None):
    """Create and configure Flask app instance

    Args:
        net: RISNetwork instance
        controller: RISController instance
        state_manager: WebStateManager instance for persistence
    """
    app = Flask(__name__)
    app.config['JSON_SORT_KEYS'] = False

    # A reverse proxy can mount WaveFlow under a fixed, trusted URL prefix.
    # It must strip the prefix before forwarding requests; this WSGI setting
    # tells Flask how to generate public URLs without trusting client headers.
    prefix = os.environ.get("WAVEFLOW_URL_PREFIX", "")
    if prefix == "/":
        prefix = ""
    if prefix and not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)+", prefix):
        raise ValueError("WAVEFLOW_URL_PREFIX must be a path such as /waveflow, without a trailing slash")
    if prefix:
        app.config["APPLICATION_ROOT"] = prefix
        original_wsgi_app = app.wsgi_app

        def prefixed_wsgi_app(environ, start_response):
            environ["SCRIPT_NAME"] = prefix
            return original_wsgi_app(environ, start_response)

        app.wsgi_app = prefixed_wsgi_app

    # Register blueprints
    from app.api import bp as api_bp
    from app.web import bp as web_bp

    # Set global network and controller references
    if net and controller:
        from app.api.bp import set_network
        set_network(net, controller, state_manager)

    app.register_blueprint(api_bp.bp)
    app.register_blueprint(web_bp.bp)
    from app.studio import bp as studio_bp
    app.register_blueprint(studio_bp)

    from app.auth import init_auth
    init_auth(app)

    return app

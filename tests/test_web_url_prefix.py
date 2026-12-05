"""The public URL mount preserves UI, assets and API at either server root or a subpath."""
from html.parser import HTMLParser
from urllib.parse import urljoin

import pytest

pytest.importorskip("flask")
from werkzeug.test import Client
from werkzeug.wrappers import Response

from app import create_app
from web_auth_helpers import test_app, login


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.base = None
        self.prefix = None
        self.assets = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "base":
            self.base = attrs["href"]
        elif tag == "meta" and attrs.get("name") == "waveflow-url-prefix":
            self.prefix = attrs["content"]
        elif tag == "script" and attrs.get("src"):
            self.assets.append(attrs["src"])
        elif tag == "link" and attrs.get("rel") == "stylesheet":
            self.assets.append(attrs["href"])


def _public_client(prefix, monkeypatch):
    """Simulate Apache ProxyPass: accept only the mount and strip it."""
    monkeypatch.setenv("WAVEFLOW_URL_PREFIX", prefix)
    app = test_app()

    def proxy(environ, start_response):
        path = environ["PATH_INFO"]
        if prefix and not path.startswith(prefix + "/"):
            return Response(status=404)(environ, start_response)
        environ["PATH_INFO"] = path[len(prefix):]
        return app(environ, start_response)

    class AuthenticatedClient(Client):
        csrf = None
        def open(self, *args, **kwargs):
            if self.csrf:
                kwargs["headers"] = {**(kwargs.get("headers") or {}), "X-WaveFlow-CSRF": self.csrf}
            return super().open(*args, **kwargs)

    client = AuthenticatedClient(proxy, Response)
    client.csrf = login(client, prefix)
    return client


@pytest.mark.parametrize("prefix", ["", "/waveflow", "/jtmk/waveflow"])
def test_mounted_web_navigation_and_assets(prefix, monkeypatch):
    client = _public_client(prefix, monkeypatch)
    landing = client.get(prefix + "/")
    if prefix:
        assert landing.status_code == 302
        assert landing.location == prefix + "/studio/"
        assert client.get("/studio/").status_code == 404
    else:
        assert landing.status_code == 200
        assert "RISNet v2.0" in landing.text

    for path in ("/studio", "/studio/"):
        response = client.get(prefix + path)
        assert response.status_code == 200
        page = Page(response.text)
        assert page.prefix == prefix
        assert page.base == prefix + "/static/studio/"
        assert len(page.assets) >= 2
        for asset in page.assets:
            public = urljoin(page.base, asset)
            assert public.startswith(prefix + "/static/studio/")
            assert client.get(public).status_code == 200

    classic = client.get(prefix + "/classic/")
    assert classic.status_code == 200
    assert "RISNet v2.0" in classic.text
    page = Page(classic.text)
    assert page.prefix == prefix
    asset = prefix + "/static/app.js"
    assert asset in page.assets
    assert client.get(asset).status_code == 200

    templates = client.get(prefix + "/studio/api/templates")
    assert templates.status_code == 200
    assert templates.json["templates"]
    template_id = templates.json["templates"][0]["id"]
    assert client.get(prefix + "/studio/api/templates/" + template_id).status_code == 200
    result = client.post(prefix + "/studio/api/cli", json={"command": "help"})
    assert result.status_code == 200
    assert "does not execute OS commands" in result.json["output"]


def test_untrusted_forwarded_prefix_is_ignored(monkeypatch):
    client = _public_client("/waveflow", monkeypatch)
    response = client.get("/waveflow/studio/", headers={"X-Forwarded-Prefix": "/spoofed"})
    assert Page(response.text).prefix == "/waveflow"
    assert Page(response.text).base == "/waveflow/static/studio/"


@pytest.mark.parametrize("prefix", ["waveflow", "/waveflow/", "//waveflow", "/../waveflow", '/bad"prefix'])
def test_invalid_prefix_is_rejected(monkeypatch, prefix):
    monkeypatch.setenv("WAVEFLOW_URL_PREFIX", prefix)
    with pytest.raises(ValueError, match="WAVEFLOW_URL_PREFIX"):
        create_app()

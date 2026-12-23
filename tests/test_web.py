"""Serving the built React UI under /app/ (#87, decision 024). The UI itself is tested with Vitest in web/."""

import pytest
from fastapi.testclient import TestClient

import app.main


@pytest.fixture
def dist(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path.parent / "secret.txt").write_text("outside the build")
    monkeypatch.setattr(app.main.settings, "web_dist", str(tmp_path))
    return tmp_path


@pytest.fixture
def client():
    return TestClient(app.main.app, base_url="https://testserver")


def test_the_page_is_served_without_a_login_and_never_cached(client, dist):
    r = client.get("/app/")

    assert r.status_code == 200 and "id=root" in r.text
    assert r.headers["cache-control"] == "no-cache"


def test_the_uis_own_routes_get_the_page(client, dist):
    for path in ("/app/matters", "/app/matters/client-a/documents"):
        assert "id=root" in client.get(path).text


def test_hashed_assets_are_cached_for_good_and_other_files_are_not(client, dist):
    asset = client.get("/app/assets/index-abc123.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    assert client.get("/app/favicon.svg").headers["cache-control"] == "no-cache"


def test_a_missing_asset_is_404_not_the_page(client, dist):
    r = client.get("/app/assets/gone-123.js")

    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_files_outside_the_build_cant_be_reached(client, dist):
    for path in ("/app/../secret.txt", "/app/%2e%2e/secret.txt", "/app/assets/%2e%2e/%2e%2e/secret.txt"):
        assert "outside the build" not in client.get(path).text


def test_app_without_a_slash_redirects(client, dist):
    r = client.get("/app", follow_redirects=False)

    assert r.status_code == 308 and r.headers["location"] == "/app/"


def test_an_unbuilt_ui_says_how_to_build_it(client, tmp_path, monkeypatch):
    monkeypatch.setattr(app.main.settings, "web_dist", str(tmp_path / "missing"))

    r = client.get("/app/")

    assert r.status_code == 503 and "npm run build" in r.json()["error"]["message"]


def test_a_relative_setting_is_read_from_the_repository_root(monkeypatch):
    monkeypatch.setattr(app.main.settings, "web_dist", "web/dist")

    assert app.main.web_dist() == app.main.ROOT / "web" / "dist"

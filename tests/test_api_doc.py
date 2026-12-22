"""docs/api.md lists every route the app serves (#104), so the UI's contract can't fall behind the code."""

import re
from pathlib import Path

from fastapi.routing import APIRoute

from app.main import app

DOC = Path(__file__).resolve().parents[1] / "docs" / "api.md"


def documented():
    """Every `METHOD /path` named in a heading, including headings that name two, like `POST /login`, `POST /logout`."""
    pairs = set()
    for heading in re.findall(r"^#+ .*$", DOC.read_text(), re.M):
        pairs.update(re.findall(r"`([A-Z]+) (/[^`#]*)`", heading))
    return pairs


def test_every_route_is_documented():
    routes = {(method, r.path) for r in app.routes if isinstance(r, APIRoute) for method in r.methods
              if method != "HEAD"}
    missing = sorted(routes - documented())
    assert not missing, f"Add these routes to docs/api.md: {missing}"


def test_doc_has_version_and_changelog():
    text = DOC.read_text()
    version = re.search(r"\*\*Version (\d+\.\d+\.\d+)\*\*", text)
    assert version, "docs/api.md must state its version"
    assert f"- **{version[1]}**" in text, "the current version needs a changelog line"

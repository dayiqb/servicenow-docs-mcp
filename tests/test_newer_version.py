"""A newer extension: latest.json names the newest server version, and a server older than that
says so in its status and once in a search, with the link to the latest release.

A .mcpb installed from a file is never updated by Claude Desktop, so without this a user would
keep an old version without knowing a newer one exists (2026-12-17)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_tools_inmemory import _call, ready  # noqa: F401  (pytest fixture)

from snow_docs_mcp import config, server, setup

RELEASE_PAGE = "https://github.com/dayiqb/servicenow-docs-mcp/releases/latest"
ROOT = Path(__file__).resolve().parents[1]


def _doc(server_field) -> dict:
    doc: dict = {"schema": 1, "indexes": {}}
    if server_field is not None:
        doc["server"] = server_field
    return doc


@pytest.fixture
def fresh():
    setup._reset_for_tests()
    server._newer_version_told = False
    yield
    setup._reset_for_tests()
    server._newer_version_told = False


def test_a_newer_server_in_latest_json_is_named(fresh) -> None:
    setup._apply_latest(_doc({"version": "99.0.0"}))
    assert setup.newer_version() == "99.0.0"


@pytest.mark.parametrize(
    "field",
    [
        None,
        {"version": config.VERSION},
        {"version": "0.1.0"},
        {"version": ""},
        {"version": 3},
        {"version": "not a version"},
        "99.0.0",
        [],
    ],
)
def test_the_same_an_older_or_an_unreadable_version_names_nothing(fresh, field) -> None:
    setup._apply_latest(_doc(field))
    assert setup.newer_version() == ""


def test_a_latest_json_without_the_field_clears_an_earlier_newer_version(fresh) -> None:
    setup._apply_latest(_doc({"version": "99.0.0"}))
    setup._apply_latest(_doc(None))
    assert setup.newer_version() == ""


def test_the_status_names_the_newer_version_and_where_to_get_it(ready, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(setup, "newer_version", lambda: "99.0.0")
    note = _call("snow_docs_status", {})["update_note"]
    assert f"ServiceNow Docs for Claude 99.0.0 is out (this is {config.VERSION})" in note
    assert RELEASE_PAGE in note


def test_the_status_says_nothing_when_this_is_the_newest(ready, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(setup, "newer_version", lambda: "")
    assert "is out" not in _call("snow_docs_status", {})["update_note"]


def test_a_search_names_the_newer_version_once(ready, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(setup, "newer_version", lambda: "99.0.0")
    monkeypatch.setattr(server, "_newer_version_told", False)
    first = _call("snow_docs_search", {"query": "incident priority"})["message"]
    assert "ServiceNow Docs for Claude 99.0.0 is out" in first and RELEASE_PAGE in first
    assert "tell the user once" in first
    second = _call("snow_docs_search", {"query": "incident priority"})["message"]
    assert "is out" not in second


def test_latest_json_names_this_version() -> None:
    """Every version bump updates latest.json too, so servers learn of a release once it is
    on main; a server that is the version named there says nothing."""
    latest = json.loads((ROOT / "index" / "latest.json").read_text(encoding="utf-8"))
    assert latest["server"] == {"version": config.VERSION}

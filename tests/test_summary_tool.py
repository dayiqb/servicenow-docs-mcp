"""snow_docs_summary: one card per answer, with what someone types into an instance (tables,
roles, properties, plugins, fields), the setup steps, and where each came from."""

from __future__ import annotations

import anyio
import pytest
from conftest import DOCS, build_fixture_index, install_index, make_entry
from mcp import Client

from snow_docs_mcp import config, setup
from snow_docs_mcp.server import PANEL_URI, mcp

INCIDENT = "australia:markdown/itsm/incident.md::"
STATES = "australia:markdown/itsm/incident.md::Incident management > States"


@pytest.fixture
def docs(monkeypatch, tmp_path, fake_models):
    monkeypatch.setattr(setup, "start", lambda: None)
    monkeypatch.setattr(setup, "request", lambda release: None)
    monkeypatch.setattr(config, "BUILTIN_ENTRIES", {"australia": make_entry()})
    monkeypatch.delenv("SNOW_DOCS_INDEX_URL", raising=False)
    install_index(
        build_fixture_index(tmp_path / "au.db", docs=DOCS), config.BUILTIN_ENTRIES["australia"]
    )


def call(**args):
    async def go():
        async with Client(mcp) as client:
            return await client.call_tool("snow_docs_summary", args)

    result = anyio.run(go)
    assert not result.is_error, result
    return result.structured_content


FACTS = [
    {"kind": "table", "name": "incident", "note": "one row per incident", "source": STATES},
    {"kind": "property", "name": "glide.incident.x", "value": "true", "source": INCIDENT},
    {"kind": "role", "name": "itil", "source": STATES},
]
STEPS = [{"text": "Open the incident list.", "path": "All > Incident > Open", "source": STATES}]


def test_the_card_numbers_its_sources_in_the_order_they_are_first_cited(docs):
    r = call(title="Incident states", facts=FACTS, steps=STEPS)
    assert r["ok"] and r["title"] == "Incident states" and r["release"] == "australia"
    assert [s["id"] for s in r["sources"]] == [STATES, INCIDENT]
    assert [s["n"] for s in r["sources"]] == [1, 2]
    first = r["sources"][0]
    assert first["title"] == "Incident management" and first["section"] == "States"
    assert first["url"].startswith("https://")
    assert [f["source"] for f in r["facts"]] == [1, 2, 1]
    assert r["facts"][1] == {
        "kind": "property",
        "name": "glide.incident.x",
        "value": "true",
        "note": "",
        "source": 2,
    }
    assert r["steps"] == [
        {"text": "Open the incident list.", "path": "All > Incident > Open", "source": 1}
    ]


def test_a_source_the_docs_never_gave_is_refused_by_name(docs):
    made_up = "australia:markdown/itsm/made-up.md::Mandatory fields"
    r = call(title="x", facts=[{"kind": "table", "name": "incident", "source": made_up}])
    assert not r["ok"] and made_up in r["message"]


def test_every_fact_and_step_names_its_source(docs):
    r = call(title="x", facts=[{"kind": "table", "name": "incident", "source": ""}])
    assert not r["ok"] and "source" in r["message"]
    r = call(title="x", steps=[{"text": "Do it.", "source": ""}])
    assert not r["ok"] and "source" in r["message"]


def test_a_fact_is_one_of_the_kinds_the_card_groups_by(docs):
    r = call(title="x", facts=[{"kind": "colour", "name": "blue", "source": STATES}])
    assert not r["ok"]
    for kind in ("table", "role", "property", "plugin", "field", "module"):
        assert kind in r["message"]


def test_a_card_is_a_summary_not_a_dump(docs):
    many = [{"kind": "table", "name": f"t{i}", "source": STATES} for i in range(13)]
    assert not call(title="x", facts=many)["ok"]
    assert not call(title="x", steps=[{"text": "s", "source": STATES}] * 13)["ok"]
    empty = call(title="x")
    assert not empty["ok"] and "nothing" in empty["message"].lower()


def test_without_a_panel_the_text_result_says_the_same_briefly(docs):
    async def go():
        async with Client(mcp) as client:
            return await client.call_tool(
                "snow_docs_summary", {"title": "Incident states", "facts": FACTS, "steps": STEPS}
            )

    text = anyio.run(go).content[0].text
    assert "incident" in text and "itil" in text and "glide.incident.x" in text


def test_the_card_is_drawn_in_the_panel_and_its_description_says_once_per_answer(docs):
    async def go():
        async with Client(mcp) as client:
            return await client.list_tools()

    tool = next(t for t in anyio.run(go).tools if t.name == "snow_docs_summary")
    assert (tool.meta or {}).get("ui", {}).get("resourceUri") == PANEL_URI
    first = tool.description.split("\n\n")[0]
    assert "once" in first and "end of an answer" in first
    assert "not for" in tool.description.lower() and "search" in tool.description.lower()
    # the title and notes speak the user's language; names stay as the docs write them
    assert "in the user's language" in tool.description
    assert tool.annotations.model_dump(exclude_none=True).get("read_only_hint") is True


def test_the_answer_rules_end_an_answer_with_the_card():
    from snow_docs_mcp.server import ANSWER_RULES

    rule = ANSWER_RULES.split("12. ", 1)[1]
    assert rule.startswith("End an answer") and "snow_docs_summary" in rule and "once" in rule


def test_readme_tells_about_the_card_and_the_pages_in_the_browser_pane():
    from pathlib import Path

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    panel = readme.split("## The panel in Claude Desktop", 1)[1].split("\n## ", 1)[0]
    assert "one card" in panel and "copies" in panel
    figures = readme.split("**A figures pane.**", 1)[1].split("\n- ", 1)[0]
    assert "browser pane" in figures

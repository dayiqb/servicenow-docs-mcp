"""snow_docs_summary: one card at the end of an answer. The task, where and who, the steps as
stages with the form fields they fill, what lies underneath, and the pages it rests on."""

from __future__ import annotations

from pathlib import Path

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


async def _call(args: dict):
    async with Client(mcp) as client:
        return await client.call_tool("snow_docs_summary", args)


def call(**args):
    result = anyio.run(_call, args)
    assert not result.is_error, result
    return result.structured_content


STEPS = [
    {"name": "Open", "text": "Open the incident list and select New.", "source": STATES},
    {
        "name": "Fill in",
        "text": "Fill in the form.",
        "source": INCIDENT,
        "fields": [
            {
                "label": "Priority",
                "value": "1 - Critical",
                "choice": True,
                "required": True,
                "hint": "Set from impact and urgency.",
            },
            {"label": "Short description", "value": "Email is down in the London office", "required": True, "hint": "A summary of the issue, e.g. Email is down."},
        ],
    },
]
TABLES = [
    {"name": "task", "label": "Task", "source": STATES},
    {"name": "incident", "label": "Incident", "parent": "task", "extends": True, "source": STATES},
]
PROPERTIES = [
    {
        "name": "glide.incident.x",
        "default": "false",
        "description": "Turns x on.",
        "source": INCIDENT,
    },
]
CARD = {
    "title": "Create an incident",
    "language": "en",
    "where": "All > Incident > Create New",
    "steps": STEPS,
    "tables": TABLES,
    "properties": PROPERTIES,
}


def test_the_card_holds_the_task_its_steps_and_their_fields(docs):
    r = call(**CARD)
    assert r["ok"] and r["title"] == "Create an incident" and r["release"] == "australia"
    assert r["where"] == ["All", "Incident", "Create New"] and "role" not in r
    assert [s["name"] for s in r["steps"]] == ["Open", "Fill in"]
    fields = r["steps"][1]["fields"]
    assert fields[0] == {
        "label": "Priority",
        "value": "1 - Critical",
        "choice": True,
        "options": [],
        "required": True,
        "hint": "Set from impact and urgency.",
    }
    assert fields[1] == {
        "label": "Short description",
        "value": "Email is down in the London office",
        "choice": False,
        "options": [],
        "required": True,
        "hint": "A summary of the issue, e.g. Email is down.",
    }
    assert r["steps"][0]["fields"] == []


def test_sources_are_numbered_in_the_order_they_are_first_cited(docs):
    r = call(**CARD)
    assert [s["id"] for s in r["sources"]] == [STATES, INCIDENT]
    assert [s["n"] for s in r["sources"]] == [1, 2]
    assert r["sources"][0]["title"] == "Incident management"
    assert r["sources"][0]["section"] == "States"
    assert r["sources"][0]["url"].startswith("https://")
    assert [s["source"] for s in r["steps"]] == [1, 2]
    assert [t["source"] for t in r["tables"]] == [1, 1]
    assert [p["source"] for p in r["properties"]] == [2]


def test_tables_come_with_their_label_and_the_table_they_hang_from(docs):
    """The tables as ServiceNow names them, label and name, each under the table it extends or
    references, so the card can draw them as the schema map does."""
    r = call(**CARD)
    assert r["tables"] == [
        {"name": "task", "label": "Task", "parent": "", "extends": False, "source": 1},
        {"name": "incident", "label": "Incident", "parent": "task", "extends": True, "source": 1},
    ]


def test_properties_come_with_their_default_and_what_they_do(docs):
    """As the docs' property tables list them: the name, the default value and a short line on
    what it does."""
    r = call(**CARD)
    assert r["properties"] == [
        {"name": "glide.incident.x", "default": "false", "description": "Turns x on.", "source": 2}
    ]
    assert "tech" not in r


def test_a_table_hangs_only_from_a_table_on_the_card(docs):
    """A parent the card does not list would leave the child hanging from nothing."""
    orphan = {"name": "incident", "label": "Incident", "parent": "task", "source": STATES}
    r = call(**{**CARD, "tables": [orphan]})
    assert not r["ok"] and "task" in r["message"]
    loop = [
        {"name": "a", "label": "A", "parent": "b", "source": STATES},
        {"name": "b", "label": "B", "parent": "a", "source": STATES},
    ]
    r = call(**{**CARD, "tables": loop})
    assert not r["ok"] and "circle" in r["message"]


def test_the_card_is_always_in_english_whatever_the_answer_is_in(docs):
    """The card is what someone takes to the instance: in the docs' own English, so a translated
    term never sends them looking for the wrong label. The answer in the chat is translated."""
    for language in ("en", "nb", "Norsk bokmål", "de"):
        assert call(**{**CARD, "language": language})["language"] == "en"


def test_a_source_the_docs_never_gave_is_refused_by_name(docs):
    made_up = "australia:markdown/itsm/made-up.md::Mandatory fields"
    r = call(**{**CARD, "steps": [{**STEPS[0], "source": made_up}]})
    assert not r["ok"] and made_up in r["message"]


def test_every_step_and_row_names_its_source(docs):
    r = call(**{**CARD, "steps": [{**STEPS[0], "source": ""}]})
    assert not r["ok"] and "source" in r["message"]
    r = call(**{**CARD, "tables": [{"name": "incident", "label": "Incident", "source": ""}]})
    assert not r["ok"] and "source" in r["message"]
    r = call(**{**CARD, "properties": [{"name": "glide.x", "source": ""}]})
    assert not r["ok"] and "source" in r["message"]


def test_a_step_has_a_short_name_for_its_tab(docs):
    long = {**STEPS[0], "name": "Open the incident list in the navigator"}
    r = call(**{**CARD, "steps": [long]})
    assert not r["ok"] and "name" in r["message"]


def test_a_card_is_a_summary_not_a_dump(docs):
    assert call(**{**CARD, "steps": [STEPS[0]] * 12})[
        "ok"
    ]  # the card lists steps down, so a dozen fit
    assert not call(**{**CARD, "steps": [STEPS[0]] * 13})["ok"]
    many = [{"label": f"F{i}"} for i in range(9)]
    assert not call(**{**CARD, "steps": [{**STEPS[1], "fields": many}]})["ok"]
    many = [{**TABLES[0], "name": f"t{i}"} for i in range(9)]
    assert not call(**{**CARD, "tables": many})["ok"]
    assert not call(**{**CARD, "properties": [PROPERTIES[0]] * 9})["ok"]
    empty = call(title="x")
    assert not empty["ok"] and "nothing" in empty["message"].lower()


def test_without_a_panel_the_text_result_says_the_same_briefly(docs):
    text = anyio.run(_call, CARD).content[0].text
    for said in ("All > Incident > Create New", "Open the incident list", "Priority",
                 "1 - Critical", "glide.incident.x"):  # fmt: skip
        assert said in text, said
    # the tables as ServiceNow writes them, under the one they hang from; a property's default
    assert "- Task [task]" in text and "  - Incident [incident], extends Task" in text
    assert "- glide.incident.x, default false: Turns x on. [2]" in text


def test_the_card_is_drawn_in_the_panel_and_its_description_says_once_per_answer(docs):
    async def go():
        async with Client(mcp) as client:
            return await client.list_tools()

    tool = next(t for t in anyio.run(go).tools if t.name == "snow_docs_summary")
    assert (tool.meta or {}).get("ui", {}).get("resourceUri") == PANEL_URI
    first = tool.description.split("\n\n")[0]
    assert "once" in first and "end of an answer" in first
    assert "not for" in tool.description.lower() and "search" in tool.description.lower()
    assert "in English" in tool.description and "the docs' own words" in tool.description
    assert "in the user's language" not in tool.description
    assert "as the form shows them" in tool.description
    # the names on screen in bold, as the docs set them, so the card can make them stand out
    assert "**bold**" in tool.description
    # the card shows the end result: each field's value for this user's task, and Claude asks
    # first for what it cannot tell, instead of handing the pick back as a list
    assert "for this user's task" in tool.description and "ask the user" in tool.description
    assert "leave the value empty" not in tool.description
    assert tool.annotations.model_dump(exclude_none=True).get("read_only_hint") is True


def test_the_answer_rules_end_an_answer_with_the_card():
    from snow_docs_mcp.server import ANSWER_RULES

    rule = ANSWER_RULES.split("12. ", 1)[1]
    assert rule.startswith("End an answer") and "snow_docs_summary" in rule and "once" in rule
    assert "do not repeat" in rule
    # the card shows the end result: fill each field for the user's task, ask for what is missing
    assert "for the user's task" in rule and "ask the user" in rule


def test_readme_tells_about_the_card_and_the_pages_in_the_browser_pane():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    panel = readme.split("## The panel in Claude Desktop", 1)[1].split("\n## ", 1)[0]
    assert "one card" in panel and "the form" in panel
    figures = readme.split("**A figures pane.**", 1)[1].split("\n- ", 1)[0]
    assert "browser pane" in figures


def test_a_value_is_one_of_the_choices_the_docs_list(docs):
    """The docs' choices are a check on the value, not something to show: a value that is not
    one of them is sent back, naming them."""
    ok = {"label": "Target", "value": "resolution", "options": ["Response", "Resolution"]}
    r = call(**{**CARD, "steps": [{**STEPS[1], "fields": [ok]}]})
    assert r["ok"], r["message"]
    (got,) = r["steps"][0]["fields"]
    assert got["value"] == "resolution" and got["options"] == [] and got["choice"] is True
    wrong = {**ok, "value": "Breach"}
    r = call(**{**CARD, "steps": [{**STEPS[1], "fields": [wrong]}]})
    assert not r["ok"] and "'Target'" in r["message"] and "Response, Resolution" in r["message"]


def test_a_field_the_docs_give_a_value_for_carries_no_other_choices(docs):
    """Once the docs say what to pick, the other choices are noise: the card shows what to set,
    and the hint says why where it matters."""
    field = {"label": "Type", "value": "SLA", "options": ["SLA", "OLA", "Underpinning contract"]}
    r = call(**{**CARD, "steps": [{**STEPS[1], "fields": [field]}]})
    (got,) = r["steps"][0]["fields"]
    assert got["value"] == "SLA" and got["options"] == [] and got["choice"] is True


def test_every_field_needs_its_value_for_the_task(docs):
    """The card shows the end result: what to set in each field for this user's task. A field
    with no value, whether it gives choices, a hint or nothing, is sent back: Claude fills it
    from what it knows of the user and the request, and asks the user what it cannot tell."""
    bare = {"label": "Name", "required": True}
    for without in (bare, {**bare, "hint": "Name that identifies it."}, {**bare, "choice": True},
                    {**bare, "options": ["A", "B"]}):
        r = call(**{**CARD, "steps": [{**STEPS[1], "fields": [without]}]})
        assert not r["ok"] and "'Name'" in r["message"] and "ask the user" in r["message"], without
    assert call(**{**CARD, "steps": [{**STEPS[1], "fields": [{**bare, "value": "P1 resolution"}]}]})["ok"]


def test_options_given_as_choice_are_taken_as_options(docs):
    """Claude reads `choice` as the choices: a list there is the options, not an error."""
    field = {"label": "Duration type", "value": "User specified duration",
             "choice": ["User specified duration", "Relative duration"]}
    r = call(**{**CARD, "steps": [{**STEPS[1], "fields": [field]}]})
    assert r["ok"], r["message"]
    (got,) = r["steps"][0]["fields"]
    assert got["options"] == [] and got["choice"] is True
    off = call(**{**CARD, "steps": [{**STEPS[1], "fields": [{**field, "value": "Sometimes"}]}]})
    assert not off["ok"]


def test_the_text_result_gives_the_value(docs):
    field = {"label": "Type", "value": "SLA", "options": ["SLA", "OLA"]}
    text = anyio.run(_call, {**CARD, "steps": [{**STEPS[1], "fields": [field]}]}).content[0].text
    assert "Type: SLA" in text and "OLA" not in text


def test_the_card_names_no_role(docs):
    """Whoever uses the docs extension is an admin: a role on the card says nothing to them."""

    async def go():
        async with Client(mcp) as client:
            return await client.list_tools()

    tool = next(t for t in anyio.run(go).tools if t.name == "snow_docs_summary")
    assert "role" not in tool.input_schema["properties"]
    assert "role" not in tool.description.lower()
    assert "Role" not in anyio.run(_call, CARD).content[0].text


def test_a_caller_that_still_gives_a_role_gets_its_card(docs):
    """Desktop keeps the tool list it read until it restarts: an older list still sends a role."""
    r = call(**{**CARD, "role": "itil"})
    assert r["ok"] and "role" not in r


def test_the_tool_asks_for_the_value_for_the_task_and_the_choices_to_check_it(docs):
    async def go():
        async with Client(mcp) as client:
            return await client.list_tools()

    tool = next(t for t in anyio.run(go).tools if t.name == "snow_docs_summary")
    props = tool.input_schema["$defs"]["SummaryFieldIn"]["properties"]
    assert "for this user's task" in props["value"]["description"] and "ask the user" in props["value"]["description"]
    assert "check" in props["options"]["description"]
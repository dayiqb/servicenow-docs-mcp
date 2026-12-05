"""snow_docs_summary: one card at the end of an answer. The task, where and who, the steps as
stages with the form fields they fill, how it runs, and the pages it rests on."""

from __future__ import annotations

import json
from pathlib import Path

import anyio
import pytest
from conftest import DOCS, build_fixture_index, install_index, make_entry
from mcp import Client
from test_flow import APPROVAL, LIFE, SLA, STAGE, UP, _cite

from snow_docs_mcp import config, server, setup
from snow_docs_mcp.server import PANEL_URI, mcp

INCIDENT = "australia:markdown/itsm/incident.md::"
STATES = "australia:markdown/itsm/incident.md::Incident management > States"
# the docs' own pages at their own paths, each holding its passage as the index gives it; a
# doc's top heading is part of its section id; the whole-page id ends in "::"
LIFE_PAGE = "markdown/it-service-management/incident-management/c_IncidentManagementStateModel.md"
SLA_PAGE = "markdown/it-service-management/service-level-management/r_TaskSLATable.md"
APPROVAL_PAGE = (
    "markdown/it-service-management/digital-product-release/dpr-approve-reject-release-task.md"
)
LIFE_ID = f"australia:{LIFE_PAGE}::"
STAGE_ID = f"australia:{SLA_PAGE}::Task SLA table > Stage values"
APPROVAL_ID = f"australia:{APPROVAL_PAGE}::Approve or reject a release task > Result"
LIFE_DOC = f"---\ntitle: Incident life cycle\nrelease: australia\n---\n\n{LIFE}"
SLA_DOC = (
    "---\ntitle: Task SLA table\nrelease: australia\n---\n\n"
    f"# Task SLA table\n\n## Stage values\n\n{STAGE}\n"
)
APPROVAL_DOC = (
    "---\ntitle: Approve or reject a release task\nrelease: australia\n---\n\n"
    f"# Approve or reject a release task\n\n## Result\n\n{APPROVAL}\n"
)
# a section past the 20,000 characters a read returns by default, its last word at the end
LONG_ID = "australia:markdown/itsm/long.md::Long section"
LONG_DOC = "# Long section\n\nThe Stage values follow. " + "filler " * 3000 + "Last is Halted.\n"


@pytest.fixture
def docs(monkeypatch, tmp_path, fake_models):
    monkeypatch.setattr(setup, "start", lambda: None)
    monkeypatch.setattr(setup, "request", lambda release: None)
    monkeypatch.setattr(config, "BUILTIN_ENTRIES", {"australia": make_entry()})
    monkeypatch.delenv("SNOW_DOCS_INDEX_URL", raising=False)
    install_index(
        build_fixture_index(
            tmp_path / "au.db",
            docs={
                **DOCS,
                LIFE_PAGE: LIFE_DOC,
                SLA_PAGE: SLA_DOC,
                APPROVAL_PAGE: APPROVAL_DOC,
                "markdown/itsm/long.md": LONG_DOC,
            },
        ),
        config.BUILTIN_ENTRIES["australia"],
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
CARD = {
    "title": "Create an incident",
    "language": "en",
    "where": "All > Incident > Create New",
    "steps": STEPS,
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


def test_the_card_is_always_in_english_whatever_the_answer_is_in(docs):
    """The card is what someone takes to the instance: in the docs' own English, so a translated
    term never sends them looking for the wrong label. The answer in the chat is translated."""
    for language in ("en", "nb", "Norsk bokmål", "de"):
        assert call(**{**CARD, "language": language})["language"] == "en"


def test_a_source_the_docs_never_gave_is_refused_by_name(docs):
    made_up = "australia:markdown/itsm/made-up.md::Mandatory fields"
    r = call(**{**CARD, "steps": [{**STEPS[0], "source": made_up}]})
    assert not r["ok"] and made_up in r["message"]


def test_every_step_names_its_source(docs):
    r = call(**{**CARD, "steps": [{**STEPS[0], "source": ""}]})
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
    empty = call(title="x")
    assert not empty["ok"] and "nothing" in empty["message"].lower()


def test_without_a_panel_the_text_result_says_the_same_briefly(docs):
    text = anyio.run(_call, CARD).content[0].text
    for said in ("All > Incident > Create New", "Open the incident list", "Priority",
                 "1 - Critical"):  # fmt: skip
        assert said in text, said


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
    # the card shows the end result: each field's value for this user's task; what Claude
    # cannot tell it leaves empty, and the card asks the user, never the chat first
    assert "for this user's task" in tool.description and "ask the user" not in tool.description
    assert "leave the value empty" in tool.description and "the card asks" in tool.description
    assert tool.annotations.model_dump(exclude_none=True).get("read_only_hint") is True


def test_the_answer_rules_end_an_answer_with_the_card():
    from snow_docs_mcp.server import ANSWER_RULES

    rule = ANSWER_RULES.split("12. ", 1)[1]
    assert rule.startswith("End an answer") and "snow_docs_summary" in rule and "once" in rule
    assert "do not repeat" in rule
    assert "how it runs" in rule and "tables and properties" not in rule
    manifest = json.loads((Path(__file__).resolve().parents[1] / "manifest.json").read_text())
    said = json.dumps(manifest["prompts"])
    assert "how it runs" in said and "tables and properties" not in said
    (tool,) = [t for t in manifest["tools"] if t["name"] == "snow_docs_summary"]
    assert "tables" not in tool["description"] and "how it runs" in tool["description"]
    # fill each field for the user's task; leave what is missing empty: the card asks for it
    assert "for the user's task" in rule and "ask the user first" not in rule
    assert "leave a value empty" in rule and "the card asks" in rule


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


def test_a_field_left_empty_is_open_on_the_card(docs):
    """What Claude cannot tell it leaves empty: the card takes it, with the docs' choices open."""
    field = {"label": "Duration type", "options": ["User specified", "Relative"]}
    r = call(**{**CARD, "steps": [{**STEPS[1], "fields": [field]}]})
    (got,) = r["steps"][0]["fields"]
    assert r["ok"] and got["value"] == "" and got["options"] == ["User specified", "Relative"]
    bare = call(**{**CARD, "steps": [{**STEPS[1], "fields": [{"label": "Name", "required": True}]}]})
    assert bare["ok"] and bare["steps"][0]["fields"][0]["value"] == ""


def test_the_researcher_never_draws_the_card():
    """A form must not open in the middle of a delegated task: the main session draws the card."""
    text = (Path(__file__).resolve().parents[1] / "agents/servicenow-docs-researcher.md").read_text()
    assert "Do not call snow_docs_summary" in text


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
    value = props["value"]["description"]
    assert "for this user's task" in value and "ask the user first" not in value and "Empty" in value
    assert "check" in props["options"]["description"]

SLA_FLOW = _cite(SLA, lambda i: STAGE_ID if i.startswith("s") else LIFE_ID).model_dump(
    by_alias=True
)
UP_FLOW = _cite(UP, lambda i: APPROVAL_ID).model_dump(by_alias=True)


def _flow_with(flow, box_id, **change):
    boxes = [{**b, **change} if b["id"] == box_id else b for b in flow["boxes"]]
    return {**flow, "boxes": boxes}


def test_the_fixture_pages_give_the_docs_passages_as_written(docs):
    for doc_id, text in ((LIFE_ID, LIFE), (STAGE_ID, STAGE), (APPROVAL_ID, APPROVAL)):
        assert server._passage_text(doc_id).strip() == text.strip(), doc_id


def test_the_card_carries_how_it_works(docs):
    r = call(**CARD, flow=SLA_FLOW)
    assert r["ok"], r["message"]
    flow = r["flow"]
    assert flow["lanes"] == ["Caller", "Assigned to", "SLA"]
    assert flow["arrows"][0] == {"from": "c1", "to": "s1"}
    numbers = {s["n"]: s["id"] for s in r["sources"]}
    assert all(isinstance(b["source"], int) and b["source"] in numbers for b in flow["boxes"])
    assert [numbers[b["source"]] for b in flow["boxes"][:1]] == [LIFE_ID]
    assert {LIFE_ID, STAGE_ID} <= set(numbers.values())
    assert list(numbers.values()) == [STATES, INCIDENT, LIFE_ID, STAGE_ID]


def test_a_flow_off_the_docs_is_refused(docs):
    r = call(**CARD, flow=_flow_with(SLA_FLOW, "s1", value="In Progress"))
    assert not r["ok"] and "In progress" in r["message"]
    off = {**SLA_FLOW, "lanes": ["Agent", "Assigned to", "SLA"]}
    off["boxes"] = [{**b, "lane": "Agent"} if b["lane"] == "Caller" else b for b in off["boxes"]]
    r = call(**CARD, flow=off)
    assert not r["ok"] and "'Agent'" in r["message"]
    # "the 2010 SLA engine" is in the Stage values passage: a lane in the docs' own words
    engine = {**SLA_FLOW, "lanes": ["Caller", "Assigned to", "SLA engine"]}
    engine["boxes"] = [
        {**b, "lane": "SLA engine"} if b["lane"] == "SLA" else b for b in engine["boxes"]
    ]
    assert call(**CARD, flow=engine)["ok"]


def test_a_flow_that_cites_no_passage_is_refused(docs):
    r = call(**CARD, flow=_flow_with(SLA_FLOW, "s1", source="australia:markdown/itsm/none.md::"))
    assert not r["ok"]


def test_a_flow_with_a_shape_problem_is_refused(docs):
    r = call(**CARD, flow={**SLA_FLOW, "lanes": ["Caller", "Assigned to", "SLA", "Extra"]})
    assert not r["ok"]


def test_a_change_approval_flow_with_an_up_arrow_passes(docs):
    r = call(**CARD, flow=UP_FLOW)
    assert r["ok"], r["message"]
    assert {"from": "p2", "to": "r2"} in r["flow"]["arrows"]


def test_a_card_without_a_flow_has_none(docs):
    assert call(**CARD)["flow"] is None


def test_a_caller_that_still_gives_tables_gets_its_card(docs):
    """An older tool list still sends tables and properties: they are ignored."""
    old = {
        "tables": [{"name": "task", "label": "Task", "source": STATES}],
        "properties": [{"name": "glide.x", "source": INCIDENT}],
    }
    r = call(**CARD, **old)
    assert r["ok"] and "tables" not in r and "properties" not in r


def test_without_a_panel_the_text_result_says_how_it_works(docs):
    text = anyio.run(_call, {**CARD, "flow": SLA_FLOW}).content[0].text
    assert "How it works:" in text
    assert "Caller State: New -> SLA Stage: In progress" in text
    assert "Assigned to State: On Hold -> SLA Stage: Paused" in text
    assert text.index("Caller State: New") < text.index(
        "SLA Stage: In progress -> SLA Stage: Paused"
    )


def _how_it_works(message):
    lines = message.splitlines()
    start = lines.index("How it works:") + 1
    return [line for line in lines[start:] if not line.startswith("[")]


def test_the_text_result_tells_how_it_works_in_time_order(docs):
    """By when the change happens, the column of the box an arrow points at: there, the cause
    (an arrow across lanes) before the step into the value."""
    assert _how_it_works(call(**CARD, flow=SLA_FLOW)["message"]) == [
        "Caller State: New -> SLA Stage: In progress",
        "Assigned to State: On Hold -> SLA Stage: Paused",
        "SLA Stage: In progress -> SLA Stage: Paused",
        "Assigned to State: In Progress -> SLA Stage: In progress",
        "SLA Stage: Paused -> SLA Stage: In progress",
        "Assigned to State: Resolved -> SLA Stage: Completed",
        "SLA Stage: In progress -> SLA Stage: Completed",
    ]


def test_the_text_result_lists_the_boxes_of_a_flow_with_no_arrows(docs):
    boxes = [b for b in SLA_FLOW["boxes"] if b["id"] in ("c1", "s1")]
    flow = {"lanes": ["Caller", "SLA"], "boxes": boxes, "arrows": []}
    r = call(**CARD, flow=flow)
    assert r["ok"], r["message"]
    assert _how_it_works(r["message"]) == ["Caller State: New", "SLA Stage: In progress"]


def test_a_key_the_flow_does_not_have_is_refused_by_name(docs):
    """An arrow label is text the figure has no place for: the call fails and says which key."""
    arrows = [{**UP_FLOW["arrows"][0], "label": "asks"}, *UP_FLOW["arrows"][1:]]
    result = anyio.run(_call, {**CARD, "flow": {**UP_FLOW, "arrows": arrows}})
    assert result.is_error
    text = result.content[0].text
    assert "flow.arrows.0.label" in text and "not permitted" in text


def test_a_flow_on_a_release_still_being_set_up_says_so(docs):
    """A box citing a release whose index is not ready gets the reason, as a step does, not
    "names no passage"."""
    setup._set("brazil", "downloading", "Downloading the brazil docs index (22%).", 0.22)
    brazil = STAGE_ID.replace("australia:", "brazil:", 1)
    r = call(**CARD, flow=_flow_with(SLA_FLOW, "s1", source=brazil))
    assert not r["ok"]
    assert "still being set up" in r["message"] and "22%" in r["message"]


def test_a_word_far_into_a_long_section_is_still_found(docs):
    flow = {
        "lanes": ["Stage"],
        "boxes": [
            {"id": "s1", "lane": "Stage", "field": "Stage", "value": "Halted", "source": LONG_ID}
        ],
        "arrows": [],
    }
    r = call(**CARD, flow=flow)
    assert r["ok"], r["message"]


def test_the_tool_describes_the_flow(docs):
    async def go():
        async with Client(mcp) as client:
            return await client.list_tools()

    tool = next(t for t in anyio.run(go).tools if t.name == "snow_docs_summary")
    assert "No other text" in tool.description
    assert "following the conditions the steps set" in tool.description
    assert "At most 3 lanes, 12 boxes and 8 columns." in tool.description
    assert "tables" not in tool.description and "properties" not in tool.description
    assert "flow" in tool.input_schema["properties"]
    assert "tables" not in tool.input_schema["properties"]
    assert "properties" not in tool.input_schema["properties"]

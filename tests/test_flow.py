"""The flow's shape: columns, and the problems Claude is told to fix."""

from itertools import pairwise

import pytest

from snow_docs_mcp.flow import columns, ground_problem, plain, shape_problem
from snow_docs_mcp.results import FlowIn


def _box(id, lane, field="State", value="x"):
    return {"id": id, "lane": lane, "field": field, "value": value, "source": "x"}


def _flow(lanes, boxes, arrows=()):
    return FlowIn.model_validate(
        {
            "lanes": lanes,
            "boxes": boxes,
            "arrows": [{"from": a, "to": b} for a, b in arrows],
        }
    )


SLA = _flow(
    ["Caller", "Assigned to", "SLA"],
    [
        _box("c1", "Caller", value="New"),
        _box("a1", "Assigned to", value="On Hold"),
        _box("a2", "Assigned to", value="In Progress"),
        _box("a3", "Assigned to", value="Resolved"),
        _box("s1", "SLA", "Stage", "In progress"),
        _box("s2", "SLA", "Stage", "Paused"),
        _box("s3", "SLA", "Stage", "In progress"),
        _box("s4", "SLA", "Stage", "Completed"),
    ],
    [
        ("c1", "s1"),
        ("a1", "s2"),
        ("a2", "s3"),
        ("a3", "s4"),
        ("s1", "s2"),
        ("s2", "s3"),
        ("s3", "s4"),
    ],
)

UP = _flow(
    ["Requested by", "Approver"],
    [
        _box("r1", "Requested by", "Approval", "Requested"),
        _box("p1", "Approver", "State", "Requested"),
        _box("p2", "Approver", "State", "Approved"),
        _box("r2", "Requested by", "Approval", "Approved"),
    ],
    [("r1", "p1"), ("p1", "p2"), ("p2", "r2"), ("r1", "r2")],
)


def _three_lanes(boxes, arrows=()):
    return _flow(["Caller", "Assigned to", "SLA"], boxes, arrows)


def _with_boxes(n):
    return _flow(["A", "B"], [_box(f"b{i}", "A" if i % 2 else "B") for i in range(n)])


def test_columns_tie_across_lanes_and_step_right_within_one():
    assert columns(SLA) == {
        "c1": 0,
        "s1": 0,
        "a1": 1,
        "s2": 1,
        "a2": 2,
        "s3": 2,
        "a3": 3,
        "s4": 3,
    }


def test_the_sla_flow_has_the_right_shape():
    assert shape_problem(SLA) == ""


def test_an_up_arrow_is_a_shape_like_any_other():
    assert shape_problem(UP) == ""


def _sla_with(extra_arrow):
    data = SLA.model_dump(by_alias=True)
    data["arrows"].append(extra_arrow)
    return FlowIn.model_validate(data)


def _long_chain(n):
    ids = [f"k{i}" for i in range(n)]
    return _flow(
        ["A"],
        [_box(i, "A") for i in ids],
        list(pairwise(ids)),
    )


@pytest.mark.parametrize(
    ("flow", "expected"),
    [
        (_flow(["A", "B", "C", "D"], []), "at most 3 lanes"),
        (_flow([], []), "1 to 3 lanes"),
        (_flow(["A", " "], []), "empty name"),
        (_flow(["A", "A"], []), "twice"),
        (_with_boxes(13), "at most 12 boxes"),
        (_flow(["A"], [_box("b1", "Nowhere")]), "Nowhere"),
        (_flow(["A"], [_box("b1", "A"), _box("b1", "A")]), "twice"),
        (_flow(["A"], [_box("b1", "A")], [("b1", "ghost")]), "ghost"),
        (_flow(["A"], [_box("b1", "A", value="x" * 25)]), "24 characters"),
        (_flow(["A"], [_box("b1", "A", value="Paused.")]), "full stop"),
        (_flow(["A"], [_box("b1", "A", field="x" * 25)]), "24 characters"),
        (_flow(["A"], [_box("b1", "A", field="State.")]), "full stop"),
        (_flow(["A"], [_box("b1", "A", field="State\nmore")]), "one line"),
        (_flow(["A"], [_box("b1", "A", field="")]), "field of box b1 is empty"),
        (_flow(["A"], [_box("b1", "A", field="  ")]), "field of box b1 is empty"),
        (_flow(["A"], [_box("b1", "A", value="")]), "value of box b1 is empty"),
        (_flow(["A"], [_box("b1", "A", value=" ")]), "value of box b1 is empty"),
        (
            _sla_with({"from": "s2", "to": "s1"}),
            "forward",
        ),
        (_long_chain(9), "at most 8 columns"),
        (
            _flow(
                ["A", "B"],
                [_box("a", "A"), _box("b", "A"), _box("c", "B")],
                [("a", "c"), ("b", "c")],
            ),
            "one box per lane",
        ),
    ],
)
def test_shape_problems_are_named(flow, expected):
    assert expected in shape_problem(flow)


@pytest.mark.parametrize(
    ("lane", "expected"),
    [
        ("x" * 25, "24 characters"),
        ("Caller\nmore", "one line"),
        ("Caller.", "full stop"),
    ],
)
def test_a_lane_name_keeps_to_the_box_rule(lane, expected):
    message = shape_problem(_flow([lane], [_box("b1", lane)]))
    assert expected in message and "lane" in message


def test_a_lane_of_24_characters_is_fine():
    assert shape_problem(_flow(["x" * 24], [_box("b1", "x" * 24)])) == ""


def test_the_cap_counts_characters():
    from snow_docs_mcp import flow

    assert flow.MAX_CHARS == 24 and not hasattr(flow, "MAX_WORDS")


def test_names_and_ids_are_compared_without_spaces_around_them():
    """A lane "A" and a lane "A " are one lane; padded ids and ends are the same box."""
    assert "twice" in shape_problem(_flow(["A", "A "], [_box("b1", "A")]))
    assert "twice" in shape_problem(_flow(["A"], [_box("b1", "A"), _box(" b1 ", "A")]))
    padded = _flow(
        [" A "],
        [_box(" b1", "A "), _box("b2 ", " A")],
        [(" b1 ", "b2 ")],
    )
    assert shape_problem(padded) == ""
    assert padded.lanes == ["A"]
    assert [(b.id, b.lane) for b in padded.boxes] == [("b1", "A"), ("b2", "A")]
    assert (padded.arrows[0].from_, padded.arrows[0].to) == ("b1", "b2")
    one = FlowIn.model_validate(
        {
            "lanes": ["A"],
            "boxes": [
                {"id": "b1", "lane": "A", "field": " State ", "value": " New ", "source": " p "}
            ],
        }
    )
    assert (one.boxes[0].field, one.boxes[0].value, one.boxes[0].source) == ("State", "New", "p")


def test_a_lane_with_no_boxes_is_named():
    message = shape_problem(_flow(["A", "Empty"], [_box("b1", "A")]))
    assert '"Empty"' in message and "no boxes" in message


def test_an_arrow_listed_twice_is_named():
    message = shape_problem(
        _flow(["A"], [_box("b1", "A"), _box("b2", "A")], [("b1", "b2"), ("b1", "b2")])
    )
    assert "b1 to b2" in message and "twice" in message


@pytest.mark.parametrize("key", [("arrows", "label"), ("boxes", "note"), (None, "legend")])
def test_a_key_the_flow_does_not_have_is_refused(key):
    """An arrow's label or a box's note would be prose the card has no place for: refused,
    not dropped."""
    from pydantic import ValidationError

    where, name = key
    data = UP.model_dump(by_alias=True)
    target = data if where is None else data[where][0]
    target[name] = "text"
    with pytest.raises(ValidationError, match=name):
        FlowIn.model_validate(data)


def test_an_arrow_within_a_lane_may_not_run_under_a_box_of_that_lane():
    """a1 to a2 would be drawn under ax and read as a1, then ax, then a2: an order nobody sent."""
    flow = _flow(
        ["A", "B"],
        [
            _box("a1", "A"),
            _box("ax", "A"),
            _box("a2", "A"),
            _box("b0", "B"),
            _box("b1", "B"),
            _box("b2", "B"),
        ],
        [("a1", "ax"), ("a1", "a2"), ("b0", "b1"), ("b1", "b2"), ("b2", "a2")],
    )
    assert columns(flow) == {"a1": 0, "ax": 1, "a2": 2, "b0": 0, "b1": 1, "b2": 2}
    message = shape_problem(flow)
    assert "a1 to a2" in message and "under the box ax" in message
    assert "through ax" in message and "drop the arrow" in message


def test_two_boxes_tied_into_one_column_are_both_named():
    flow = _flow(
        ["A", "B"],
        [_box("x1", "A"), _box("x2", "A"), _box("y1", "B")],
        [("x1", "y1"), ("x2", "y1")],
    )
    message = shape_problem(flow)
    assert "x1" in message and "x2" in message


@pytest.mark.parametrize("arrow", [("c1", "s1"), ("s1", "c1")])
def test_an_arrow_may_not_pass_through_a_box(arrow):
    flow = _three_lanes(
        [
            _box("c1", "Caller"),
            _box("a0", "Assigned to"),
            _box("s1", "SLA", "Stage"),
        ],
        [arrow, ("a0", "s1")],
    )
    message = shape_problem(flow)
    assert "a0" in message
    assert "pass" in message


def test_a_cycle_through_ties_is_refused():
    flow = _flow(
        ["A", "B"],
        [_box("a1", "A"), _box("a2", "A"), _box("b1", "B"), _box("b2", "B")],
        [("a1", "a2"), ("b1", "b2"), ("a2", "b1"), ("b2", "a1")],
    )
    assert "forward" in shape_problem(flow)


LIFE = (
    "| State | Description |\n| New | Incident is logged. |\n"
    "| In Progress | Incident is assigned. |\n"
    "| On Hold | If the caller updates the incident, the state changes to **In Progress**. "
    "The user in the **Assigned to** field is notified. |\n"
    "| Resolved | A fix is provided. |"
)
STAGE = (
    "Task SLA table > Stage values\n\nThe following **Stage** values are defined:\n"
    "- **In progress**\n- **Cancelled**\n- **Paused**\n- **Completed**"
)
APPROVAL = (
    "The **Requested by** user submits the change request; its **Approval** is Requested. "
    "The approver opens the approval record. Its **State** updates from Requested to Approved, "
    "and the change request's **Approval** becomes Approved."
)


def _cite(flow, source_of):
    """The flow with each box's source set by its id's first letter."""
    data = flow.model_dump(by_alias=True)
    for b in data["boxes"]:
        b["source"] = source_of(b["id"])
    return FlowIn.model_validate(data)


SLA_CITED = _cite(SLA, lambda i: "stage" if i.startswith("s") else "life")
UP_CITED = _cite(UP, lambda i: "approval")
PASSAGES = {"life": LIFE, "stage": STAGE, "approval": APPROVAL}


def _grounded(flow, passages=PASSAGES):
    return ground_problem(flow, passages.get)


def _one(field="State", value="x", source="p", lane="A"):
    return _flow(
        [lane], [{"id": "b1", "lane": lane, "field": field, "value": value, "source": source}]
    )


def _set_value(flow, box_id, value):
    data = flow.model_dump(by_alias=True)
    for b in data["boxes"]:
        if b["id"] == box_id:
            b["value"] = value
    return FlowIn.model_validate(data)


def test_a_flow_from_its_passages_is_grounded():
    assert _grounded(SLA_CITED) == ""
    assert _grounded(UP_CITED) == ""


def test_a_value_must_be_in_its_own_passage_as_written():
    message = _grounded(_set_value(SLA_CITED, "s1", "In Progress"))
    assert "'In Progress'" in message
    assert "the docs write it as 'In progress'" in message


def test_a_word_the_passage_lacks_is_named_with_the_passage():
    message = _grounded(_set_value(SLA_CITED, "s2", "Halted"))
    assert "'Halted'" in message
    assert "does not appear" in message
    assert "stage" in message


def test_a_word_inside_another_word_is_not_a_match():
    assert (
        _grounded(_one(field="Stat", value="Paused", source="stage", lane="Stage"), PASSAGES) != ""
    )
    assert (
        _grounded(_one(field="Stage", value="Pause", source="stage", lane="Stage"), PASSAGES) != ""
    )


def test_markup_and_line_breaks_do_not_hide_a_value():
    passages = {"p": "<td>\n\nIn\nprogress\n\n</td>"}
    assert _grounded(_one(field="progress", value="In progress", lane="progress"), passages) == ""


def test_a_value_is_matched_literally():
    passages = {"p": "Priority 1 - Critical (default)"}
    assert _grounded(_one(field="Priority", value="1 - Critical", lane="Priority"), passages) == ""
    assert _grounded(_one(field="Priority", value="(default)", lane="Priority"), passages) == ""
    assert _grounded(_one(field="Priority", value="1 . Critical", lane="Priority"), passages) != ""


def test_a_lane_must_be_named_in_a_cited_passage():
    def with_lane(old, new):
        data = SLA_CITED.model_dump(by_alias=True)
        data["lanes"] = [new if x == old else x for x in data["lanes"]]
        for b in data["boxes"]:
            if b["lane"] == old:
                b["lane"] = new
        return FlowIn.model_validate(data)

    assert "'SLA engine'" in _grounded(with_lane("SLA", "SLA engine"))
    assert _grounded(with_lane("Caller", "Agent")) != ""
    assert _grounded(with_lane("Assigned to", "assigned to")) == ""


def test_a_box_problem_comes_before_a_lane_problem():
    flow = _flow(
        ["Nobody"],
        [{"id": "b1", "lane": "Nobody", "field": "Stage", "value": "Halted", "source": "stage"}],
    )
    assert "'Halted'" in _grounded(flow)


def test_an_unknown_passage_is_refused_by_id():
    message = _grounded(_one(source="ghost-id"))
    assert "ghost-id" in message


def test_plain_strips_markup_without_gluing_words():
    assert plain("**In** `progress` __now__ *ok*") == "In progress now ok"
    assert plain("<td>New</td><td>Open</td>") == "New Open"


def test_a_comparison_sign_is_not_a_tag():
    assert plain("if x < 5 and y > 3") == "if x < 5 and y > 3"
    assert (
        _grounded(
            _one(field="x", value="5 and y", lane="x", source="p"), {"p": "if x < 5 and y > 3"}
        )
        == ""
    )
    assert plain("<td>New</td><td>Open</td>") == "New Open"


@pytest.mark.parametrize(
    "text",
    ["**In progress**", "`In progress`", "**In** progress", "__In progress__", "*In progress*"],
)
def test_paired_emphasis_is_removed(text):
    assert plain(text) == "In progress"


def test_a_lone_marker_is_kept_as_written():
    assert plain("Match files like *.js here") == "Match files like *.js here"
    assert plain("1 * 2 * 3") == "1 * 2 * 3"
    assert plain("a __init__ b") == "a init b"
    assert plain("u_field_name and snake_case_x") == "u_field_name and snake_case_x"
    passages = {"p": "Match files like *.js here; set u_field_name"}
    assert (
        _grounded(_one(field="u_field_name", value="*.js", lane="files", source="p"), passages)
        == ""
    )

"""The flow's shape: columns, and the problems Claude is told to fix."""

from itertools import pairwise

import pytest

from snow_docs_mcp.flow import columns, shape_problem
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

"""The shape of a flow: which column each box sits in, and what is wrong with the flow.

Boxes of different lanes joined by an arrow share a column; an arrow within a lane
steps one column to the right. The messages are read by Claude, which fixes the flow.
"""

from __future__ import annotations

from snow_docs_mcp.results import FlowIn

MAX_LANES = 3
MAX_BOXES = 12
MAX_COLUMNS = 8
MAX_WORDS = 24  # characters, not words


def _roots(flow: FlowIn) -> dict[str, str]:
    """Union-find over the arrows that join two lanes: box id to the id of its group."""
    lane = {b.id: b.lane for b in flow.boxes}
    parent = {b.id: b.id for b in flow.boxes}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a in flow.arrows:
        if a.from_ in lane and a.to in lane and lane[a.from_] != lane[a.to]:
            parent[find(a.from_)] = find(a.to)
    return {b.id: find(b.id) for b in flow.boxes}


def _has_cycle(flow: FlowIn) -> bool:
    """True when the arrows within one lane lead back to where they started."""
    lane = {b.id: b.lane for b in flow.boxes}
    out: dict[str, list[str]] = {b.id: [] for b in flow.boxes}
    for a in flow.arrows:
        if lane[a.from_] == lane[a.to]:
            out[a.from_].append(a.to)
    state: dict[str, int] = {}  # 1 on the path, 2 done

    def visit(x: str) -> bool:
        state[x] = 1
        for y in out[x]:
            if state.get(y) == 1 or (y not in state and visit(y)):
                return True
        state[x] = 2
        return False

    return any(b.id not in state and visit(b.id) for b in flow.boxes)


def columns(flow: FlowIn) -> dict[str, int]:
    """Each box's column. The arrows must lead forward (no cycle) for this to settle."""
    lane = {b.id: b.lane for b in flow.boxes}
    root = _roots(flow)
    col = {r: 0 for r in set(root.values())}
    for _ in range(len(flow.boxes)):
        for a in flow.arrows:
            if lane[a.from_] == lane[a.to]:
                col[root[a.to]] = max(col[root[a.to]], col[root[a.from_]] + 1)
    return {i: col[r] for i, r in root.items()}


def shape_problem(flow: FlowIn) -> str:
    """The first problem in the flow, as a message to act on; empty when it is fine."""
    if len(flow.lanes) > MAX_LANES:
        return (
            f"The flow has {len(flow.lanes)} lanes; use at most {MAX_LANES} lanes. "
            "Merge or drop a lane and send the flow again."
        )
    for name in flow.lanes:
        if flow.lanes.count(name) > 1:
            return f'The lane "{name}" is listed twice. List each lane once.'
    if len(flow.boxes) > MAX_BOXES:
        return (
            f"The flow has {len(flow.boxes)} boxes; use at most {MAX_BOXES} boxes. "
            "Keep the boxes that carry the answer and drop the rest."
        )
    for b in flow.boxes:
        if b.lane not in flow.lanes:
            return (
                f'The box {b.id} sits in the lane "{b.lane}", which is not in lanes '
                f"({', '.join(flow.lanes)}). Put it in one of those or add the lane."
            )
    seen: set[str] = set()
    for b in flow.boxes:
        if b.id in seen:
            return f'The id "{b.id}" is used twice. Give each box its own id.'
        seen.add(b.id)
    for a in flow.arrows:
        for end in (a.from_, a.to):
            if end not in seen:
                return (
                    f'The arrow {a.from_} to {a.to} points at "{end}", which is not a box id. '
                    "Use the id of a box in boxes."
                )
    for b in flow.boxes:
        if len(b.value) > MAX_WORDS:
            return (
                f'The value of box {b.id} ("{b.value}") is {len(b.value)} characters; '
                f"use at most {MAX_WORDS} characters. Shorten it to the value as the docs write it."
            )
        if b.value.rstrip().endswith("."):
            return f'The value of box {b.id} ends with a full stop. Write it without one: "{b.value.rstrip().rstrip(".")}".'
        if "\n" in b.field or "\n" in b.value:
            return f"The field and the value of box {b.id} must each be on one line. Remove the line break."
    if _has_cycle(flow):
        return (
            "The arrows within one lane lead back to a box they came from. "
            "Arrows within a lane must go forward, from earlier to later; remove or turn the one that returns."
        )

    root = _roots(flow)
    lane_of = {b.id: b.lane for b in flow.boxes}
    for lane in flow.lanes:
        in_lane = [b.id for b in flow.boxes if b.lane == lane]
        for i, x in enumerate(in_lane):
            for y in in_lane[i + 1 :]:
                if root[x] == root[y]:
                    return (
                        f'The boxes {x} and {y} are in the lane "{lane}" and are tied into one column '
                        "by the arrows. Keep one box per lane in a column: "
                        "point the arrows at one of them, or step from one to the other with an arrow."
                    )
    col = columns(flow)
    for lane in flow.lanes:
        in_lane = [b.id for b in flow.boxes if b.lane == lane]
        for i, x in enumerate(in_lane):
            for y in in_lane[i + 1 :]:
                if col[x] == col[y]:
                    return (
                        f'The boxes {x} and {y} both land in column {col[x] + 1} of the lane "{lane}". '
                        "Keep one box per lane in a column: join them with an arrow so one steps right of the other."
                    )
    width = max(col.values(), default=-1) + 1
    if width > MAX_COLUMNS:
        return (
            f"The flow is {width} columns wide; use at most {MAX_COLUMNS} columns. "
            "Shorten the chains of arrows within a lane, or drop boxes."
        )
    index = {name: i for i, name in enumerate(flow.lanes)}
    for a in flow.arrows:
        lo, hi = sorted((index[lane_of[a.from_]], index[lane_of[a.to]]))
        for b in flow.boxes:
            if (
                col[b.id] == col[a.from_]
                and lo < index[b.lane] < hi
                and b.id not in (a.from_, a.to)
            ):
                return (
                    f"The arrow {a.from_} to {a.to} would pass through the box {b.id}, "
                    f'which sits between them in the lane "{b.lane}". '
                    "Move the box to another column, or route the arrow through it."
                )
    return ""

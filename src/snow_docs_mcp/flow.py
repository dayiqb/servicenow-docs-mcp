"""The shape of a flow: which column each box sits in, and what is wrong with the flow.

Boxes of different lanes joined by an arrow share a column; an arrow within a lane
steps one column to the right. The messages are read by Claude, which fixes the flow.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from snow_docs_mcp.results import Flow, FlowIn

MAX_LANES = 3
MAX_BOXES = 12
MAX_COLUMNS = 8
MAX_CHARS = 24  # a field, value or lane name: a name, not a sentence


def _roots(flow: FlowIn | Flow) -> dict[str, str]:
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


def _cycle(flow: FlowIn) -> list[str]:
    """The ids of the boxes on a loop of the arrows, or [] when time only moves forward.

    The nodes are the tie groups; the edges are the arrows within a lane.
    """
    lane = {b.id: b.lane for b in flow.boxes}
    root = _roots(flow)
    out: dict[str, list[str]] = {r: [] for r in set(root.values())}
    for a in flow.arrows:
        if lane[a.from_] == lane[a.to]:
            out[root[a.from_]].append(root[a.to])
    state: dict[str, int] = {}  # 1 on the path, 2 done
    path: list[str] = []

    def visit(x: str) -> list[str]:
        state[x] = 1
        path.append(x)
        for y in out[x]:
            if state.get(y) == 1:
                return path[path.index(y) :]
            if y not in state and (found := visit(y)):
                return found
        state[x] = 2
        path.pop()
        return []

    for r in out:
        if r not in state and (found := visit(r)):
            loop = set(found)
            return [b.id for b in flow.boxes if root[b.id] in loop]
    return []


def columns(flow: FlowIn | Flow) -> dict[str, int]:
    """Each box's column, for the flow Claude sends or the one the card carries. The arrows
    must lead forward (no cycle) for this to settle."""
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
    if not flow.lanes:
        return f"The flow has no lanes; it needs 1 to {MAX_LANES} lanes. Add the lanes the boxes sit in."
    for name in flow.lanes:
        if not name.strip():
            return "A lane has an empty name. Give every lane a name."
        if flow.lanes.count(name) > 1:
            return f'The lane "{name}" is listed twice. List each lane once.'
        # a lane name keeps to the box rule: a name the docs use, not a sentence
        if "\n" in name:
            return f'The lane "{name}" must be on one line. Remove the line break.'
        if len(name) > MAX_CHARS:
            return (
                f'The lane "{name}" is {len(name)} characters; use at most {MAX_CHARS} characters. '
                "Name it as the docs name the actor."
            )
        if name.endswith("."):
            return f'The lane "{name}" ends with a full stop. Write it without one: "{name.rstrip(".")}".'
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
    for lane in flow.lanes:
        if not any(b.lane == lane for b in flow.boxes):
            return f'The lane "{lane}" has no boxes. Put a box in it or drop the lane.'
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
    pairs = [(a.from_, a.to) for a in flow.arrows]
    for a in flow.arrows:
        if pairs.count((a.from_, a.to)) > 1:
            return f"The arrow {a.from_} to {a.to} is listed twice. List each arrow once."
    for b in flow.boxes:
        for what, text in (("field", b.field), ("value", b.value)):
            if not text.strip():
                return f"The {what} of box {b.id} is empty. Write the {what} as the docs do."
            if "\n" in text:
                return f"The {what} of box {b.id} must be on one line. Remove the line break."
            if len(text) > MAX_CHARS:
                return (
                    f'The {what} of box {b.id} ("{text}") is {len(text)} characters; '
                    f"use at most {MAX_CHARS} characters. Shorten it to the words the docs use."
                )
            if text.rstrip().endswith("."):
                return f'The {what} of box {b.id} ends with a full stop. Write it without one: "{text.rstrip().rstrip(".")}".'
    loop = _cycle(flow)
    if loop:
        return (
            f"The arrows lead back to where they started, through the boxes {', '.join(loop)}. "
            "Time must only move forward; remove or turn the arrow that returns."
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
    # an arrow within a lane is drawn along it: a box of that lane between its ends would sit on
    # the arrow and read as a step in an order nobody sent
    for a in flow.arrows:
        if lane_of[a.from_] != lane_of[a.to]:
            continue
        for b in flow.boxes:
            if b.lane == lane_of[a.from_] and col[a.from_] < col[b.id] < col[a.to]:
                return (
                    f"The arrow {a.from_} to {a.to} runs under the box {b.id}, which stands between "
                    f'them in the lane "{b.lane}". Step through {b.id} ({a.from_} to {b.id}, '
                    f"{b.id} to {a.to}), or drop the arrow."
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


_TAG = re.compile(r"</?[A-Za-z][^<>]*>")
_EMPHASIS = (
    re.compile(r"\*\*(.+?)\*\*"),
    re.compile(r"(?<!\w)__(.+?)__(?!\w)"),
    re.compile(r"\*(?!\s)([^*]+?)(?<!\s)\*"),
    re.compile(r"(?<!\w)_(?!\s)([^_]+?)(?<!\s)_(?!\w)"),
    re.compile(r"`([^`]*)`"),
)


def plain(text: str) -> str:
    """The passage as words: HTML tags and paired markdown emphasis removed, whitespace collapsed.

    Tags are `<` plus a letter or `/` up to `>`, so a comparison sign stays. Emphasis is
    `**x**`, `__x__`, `*x*`, `_x_` (not inside a word) and `x` in backticks; the text inside
    stays. A lone `*` or `_`, as in `*.js` or `u_field_name`, is left as written.
    """
    text = _TAG.sub(" ", text)
    for pattern in _EMPHASIS:
        text = pattern.sub(r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _find(word: str, text: str, *, ignore_case: bool = False) -> re.Match[str] | None:
    flags = re.IGNORECASE if ignore_case else 0
    return re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, flags)


def ground_problem(flow: FlowIn, text_of: Callable[[str], str | None]) -> str:
    """The first word in the flow that its passage does not say; empty when all are grounded.

    A box's field and value must occur in the passage it cites, as written; a lane
    must occur, in any case, in at least one cited passage. Boxes are checked first.
    """
    texts: dict[str, str] = {}
    for b in flow.boxes:
        if b.source not in texts:
            raw = text_of(b.source)
            if raw is None:
                return (
                    f'The box {b.id} cites "{b.source}", which names no passage. '
                    "Cite the id of a passage the search or read returned."
                )
            texts[b.source] = plain(raw)
        text = texts[b.source]
        for what, word in (("field", b.field), ("value", b.value)):
            if _find(word, text):
                continue
            if near := _find(word, text, ignore_case=True):
                return (
                    f"'{word}' is not in the passage for {b.field}; "
                    f"the docs write it as '{near.group(0)}'. Use that spelling."
                )
            return (
                f"'{word}' does not appear in {b.source}: take the {what} "
                "as that passage writes it, or cite the passage that has it."
            )
    for lane in flow.lanes:
        if not any(_find(lane, text, ignore_case=True) for text in texts.values()):
            return (
                f"The lane '{lane}' is not named in any passage the boxes cite. "
                "Name the lane as the docs do, or cite the passage that names it."
            )
    return ""

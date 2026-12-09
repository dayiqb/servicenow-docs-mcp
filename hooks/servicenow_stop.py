"""Stop hook: an answer to a ServiceNow question rests on the docs, and its steps on a card.

Reads the hook payload (JSON) on stdin. It sends Claude back once in two cases, and otherwise
prints nothing. When the turn answers a ServiceNow question, no docs tool was called in it,
and the answer cites no passage a docs tool returned earlier in the session: to search the
docs. When the turn read the docs (or had the docs researcher read them) and the answer gives
steps, but no task card was drawn: to draw the card with snow_docs_summary.

It never sends back twice in a row (`stop_hook_active`), and not at all when the docs are not
installed, where Claude could only fail again. Set SNOW_DOCS_STOP_HOOK=off to turn it off.
Standard library only, so it runs before the plugin's environment exists.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
from pathlib import Path


def _sibling(name: str):
    """One of the other hooks in this folder, loaded from its file: hooks run as scripts."""
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).resolve().parent / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_prompt = _sibling("servicenow_prompt")
_script_check = _sibling("servicenow_script_check")
looks_like_servicenow, typed = _prompt.looks_like_servicenow, _prompt.typed
docs_extension, extensions_dir = _script_check.docs_extension, _script_check.extensions_dir

# Any docs tool, whatever the server is called: the extension, a plugin, `claude mcp add`.
_DOCS_TOOL = re.compile(r"(?:^|__)snow_docs_(?!status\b|sdk_status\b)\w+$")
# A passage id as the docs tools give it and the rules ask Claude to cite it: [release:path::heading]
_CITATION = re.compile(r"\[((?:australia|brazil):[^\]\s]+?::[^\]]+)\]")

# The card and the read, whatever the server is called; the researcher, whatever the plugin is.
_READ_TOOL = re.compile(r"(?:^|__)snow_docs_read$")
_CARD_TOOL = re.compile(r"(?:^|__)snow_docs_summary$")
_RESEARCHER = re.compile(r"(?:^|:)servicenow-docs-researcher$")
_NUMBERED = re.compile(r"^\s*\d+[.)]\s")
# A line headed by its term in bold explains that term: a list of things, not steps.
_TERM_FIRST = re.compile(r"^\s*\d+[.)]\s+\*\*")
_BOLD = re.compile(r"\*\*[^*\n]+\*\*")
# A list item, and one that is a quote: in « », " ", “ ” or ' '.
_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_QUOTED_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+[«\"“‘']")


# How the server starts the text of a refused card (server.py's CARD_REFUSED).
_CARD_REFUSED = "The card was not shown"


def _card_drawn(block: dict) -> bool:
    """Whether a card call's result block is a drawn card. A refused call comes back as an
    error result, and Claude Code writes `is_error: true` on its block (seen in real
    transcripts): that is not drawn. Otherwise the text decides. The server's text for a
    refused card starts "The card was not shown", for a drawn one "Showing the card"; an older
    server sent JSON, where `ok: false` is refused. Any other text was put there by another
    plugin's hook (context-mode puts a stand-in in place of a large result): what the card said
    cannot be told, and sending Claude back on a guess could draw the card twice, so it counts."""
    if block.get("is_error") is True:
        return False
    text = _result_text(block)
    if text.lstrip().startswith(_CARD_REFUSED):
        return False
    try:
        data = json.loads(text)
    except ValueError:
        return True
    return not isinstance(data, dict) or data.get("ok") is not False


REASON_CARD = (
    "This answer gives steps from the docs but no task card. Call snow_docs_summary once "
    "with the steps, the fields and their passage ids; leave a value empty where you cannot "
    "tell it, and the card asks the user. Do not repeat the steps. If the answer tells no task "
    "to do in the instance, end the turn as it is."
)

REASON = (
    "This answers a ServiceNow question, but no docs were checked in this turn. Call "
    "snow_docs_search (in English, ServiceNow's terms) and snow_docs_read for steps, then "
    "answer only from the passages with [id] citations. If a passage the docs tools returned "
    "earlier in this conversation already covers it, cite its [id] instead. If the docs do "
    "not cover it, say so."
)


def _blocks(entry: dict) -> list:
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return content if isinstance(content, list) else []


def _is_prompt(entry: dict) -> bool:
    """A prompt, as opposed to a tool's result coming back: the user's or one the app wrote."""
    if entry.get("type") != "user" or entry.get("isSidechain"):
        return False
    blocks = _blocks(entry)
    return bool(blocks) and not any(b.get("type") == "tool_result" for b in blocks)


def _from_the_user(entry: dict) -> bool:
    """Typed by the user. A skill's text, a summary after compaction and another session's
    message are prompts the app wrote: they are marked, or come from someone else."""
    if entry.get("isMeta") or entry.get("isCompactSummary"):
        return False
    origin = entry.get("origin")
    return origin is None or (isinstance(origin, dict) and origin.get("kind") == "human")


def _text(blocks: list, kind: str = "text") -> str:
    return "\n".join(b.get("text", "") for b in blocks if b.get("type") == kind)


def _result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return ""


def _turn_start(entries: list[dict]) -> int | None:
    """Where the turn that ends now starts, when the user typed its prompt."""
    start = max((i for i, e in enumerate(entries) if _is_prompt(e)), default=None)
    if start is None or not _from_the_user(entries[start]):
        return None
    return start


def send_back_for_card(entries: list[dict]) -> bool:
    """Whether the turn that ends now gave steps from the docs and drew no card.

    That is: the user asked, the turn read the docs (snow_docs_read, or the docs researcher),
    no card call in it came back drawn, and the last answer holds three or more numbered lines,
    two of them with a **name** on screen as the docs set it: steps, not a list of reasons.
    """
    start = _turn_start(entries)
    if start is None:
        return False
    read, cards, drawn = False, set(), False
    for entry in entries[start + 1 :]:
        for block in _blocks(entry):
            if block.get("type") == "tool_use":
                name = block.get("name", "")
                kind = (block.get("input") or {}).get("subagent_type", "")
                if _READ_TOOL.search(name) or (
                    name in ("Agent", "Task") and _RESEARCHER.search(str(kind))
                ):
                    read = True
                elif _CARD_TOOL.search(name):
                    cards.add(block.get("id"))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in cards:
                drawn = drawn or _card_drawn(block)
    if not read or drawn:
        return False
    said = [_text(_blocks(e)) for e in entries[start + 1 :] if e.get("type") == "assistant"]
    last = next((t for t in reversed(said) if t.strip()), "")
    steps = [
        line for line in last.splitlines() if _NUMBERED.match(line) and not _TERM_FIRST.match(line)
    ]
    return len(steps) >= 3 and sum(bool(_BOLD.search(line)) for line in steps) >= 2


def _asks_rather_than_answers(text: str) -> bool:
    """Whether the answer is a list of things to ask, each in quotes: questions to try the
    docs with, not facts about ServiceNow. Most of its items, and at least three, are quoted."""
    items = [line for line in text.splitlines() if _ITEM.match(line)]
    quoted = sum(bool(_QUOTED_ITEM.match(line)) for line in items)
    return quoted >= 3 and 2 * quoted > len(items)


def send_back(entries: list[dict]) -> bool:
    """Whether the turn that ends now answered a ServiceNow question from memory.

    That is: the user asked it, the turn called no tool at all (work on ServiceNow code
    names ServiceNow without asking how it works), and the answer cites no passage the docs
    tools returned earlier in the session.
    """
    start = _turn_start(entries)
    if start is None:
        return False
    if not looks_like_servicenow(typed(_text(_blocks(entries[start])))):
        return False
    if any(b.get("type") == "tool_use" for e in entries[start + 1 :] for b in _blocks(e)):
        return False  # it did work, or checked the docs
    docs_ids: set[str] = set()  # tool_use ids of docs calls, all session
    returned = []  # what the docs tools returned, all session
    for i, entry in enumerate(entries):
        for block in _blocks(entry):
            if block.get("type") == "tool_use" and _DOCS_TOOL.search(block.get("name", "")):
                if i > start:
                    return False  # the docs were checked in this turn
                docs_ids.add(block.get("id"))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in docs_ids:
                returned.append(_result_text(block))
    said = "\n".join(
        _text(_blocks(e)) for e in entries[start + 1 :] if e.get("type") == "assistant"
    )
    if _asks_rather_than_answers(said):
        return False
    cited = set(_CITATION.findall(said))
    seen = "\n".join(returned)
    return not (cited and all(c in seen for c in cited))


def _docs_installed() -> bool:
    try:
        import snow_docs_mcp  # noqa: F401 - a checkout with its environment
    except ImportError:
        return docs_extension(extensions_dir()) is not None
    return True


def main() -> int:
    if os.environ.get("SNOW_DOCS_STOP_HOOK", "").strip().lower() in ("off", "0", "false"):
        return 0
    try:
        # Claude Code sends UTF-8; on Windows sys.stdin would read it in the system's code page.
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace") or "null")
    except ValueError:
        return 0
    if not isinstance(payload, dict) or payload.get("stop_hook_active"):
        return 0
    try:
        with open(payload.get("transcript_path") or "", encoding="utf-8", errors="replace") as f:
            entries = [e for e in (_json(line) for line in f) if isinstance(e, dict)]
    except OSError:
        return 0
    reason = REASON if send_back(entries) else REASON_CARD if send_back_for_card(entries) else None
    if reason and _docs_installed():
        sys.stdout.write(json.dumps({"decision": "block", "reason": reason}))
    return 0


def _json(line: str):
    try:
        return json.loads(line)
    except ValueError:
        return None


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001 - a hook must never keep a turn from ending
        sys.exit(0)

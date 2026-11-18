"""The Stop hook: an answer to a ServiceNow question rests on the docs.

When Claude is about to end a turn that answers a ServiceNow question, without having called
a docs tool in that turn, and its answer cites no passage the docs tools returned earlier in
the session, the hook sends it back once to search the docs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "hooks" / "servicenow_stop.py"

QUESTION = "How do I make a field mandatory on the incident form in ServiceNow?"
CITED = "australia:markdown/platform/ui-policies.md::Create a UI policy"
SEARCH = "mcp__ServiceNow_Docs__snow_docs_search"


def prompt(text: str, **marks) -> dict:
    entry = {
        "type": "user",
        "origin": {"kind": "human"},
        "message": {"role": "user", "content": text},
    }
    return {**entry, **marks}


def answer(text: str) -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def call(name: str, n: int) -> dict:
    block = {"type": "tool_use", "id": f"t{n}", "name": name, "input": {"query": "x"}}
    return {"type": "assistant", "message": {"content": [block]}}


def result(n: int, text: str) -> dict:
    block = {
        "type": "tool_result",
        "tool_use_id": f"t{n}",
        "content": [{"type": "text", "text": text}],
    }
    return {"type": "user", "message": {"role": "user", "content": [block]}}


def docs_result(n: int) -> dict:
    return result(n, json.dumps({"hits": [{"id": CITED, "text": "UI policies make a field..."}]}))


def run(tmp_path: Path, entries: list[dict], **extra) -> subprocess.CompletedProcess:
    transcript = tmp_path / "session.jsonl"
    transcript.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    payload = {"hook_event_name": "Stop", "transcript_path": str(transcript)}
    payload.update(extra.pop("payload", {}))
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        env={**os.environ, **extra},
        timeout=30,
        check=False,
    )


def blocked(out: subprocess.CompletedProcess) -> str | None:
    assert out.returncode == 0, out.stderr
    if not out.stdout.strip():
        return None
    data = json.loads(out.stdout)
    assert data["decision"] == "block"
    return data["reason"]


def test_an_answer_from_memory_is_sent_back_to_the_docs(tmp_path):
    reason = blocked(run(tmp_path, [prompt(QUESTION), answer("Use a UI policy.")]))
    assert reason is not None
    assert "snow_docs_search" in reason and "[id]" in reason


def test_an_answer_after_a_docs_call_in_the_turn_ends(tmp_path):
    entries = [
        prompt(QUESTION),
        call(SEARCH, 1),
        docs_result(1),
        answer(f"Use a UI policy [{CITED}]."),
    ]
    assert blocked(run(tmp_path, entries)) is None


def test_any_docs_tool_counts_whatever_the_server_is_called(tmp_path):
    name = "mcp__plugin_servicenow-docs_servicenow-docs__snow_docs_api"
    entries = [
        prompt(QUESTION),
        call(name, 1),
        result(1, "{}"),
        answer("addEncodedQuery takes a string."),
    ]
    assert blocked(run(tmp_path, entries)) is None


def test_an_answer_that_cites_what_the_docs_gave_earlier_ends(tmp_path):
    entries = [
        prompt("What is a UI policy in ServiceNow?"),
        call(SEARCH, 1),
        docs_result(1),
        answer(f"A UI policy sets fields on a form [{CITED}]."),
        prompt(QUESTION),
        answer(f"With a UI policy, as above [{CITED}]."),
    ]
    assert blocked(run(tmp_path, entries)) is None


def test_a_citation_the_docs_never_returned_does_not_count(tmp_path):
    made_up = "australia:markdown/made-up.md::Mandatory fields"
    entries = [prompt(QUESTION), answer(f"Use a UI policy [{made_up}].")]
    assert blocked(run(tmp_path, entries)) is not None


def test_a_docs_call_in_an_earlier_turn_alone_does_not_count(tmp_path):
    entries = [
        prompt("What is a UI policy in ServiceNow?"),
        call(SEARCH, 1),
        docs_result(1),
        answer(f"A UI policy sets fields on a form [{CITED}]."),
        prompt(QUESTION),
        answer("Use a client script with g_form.setMandatory."),
    ]
    assert blocked(run(tmp_path, entries)) is not None


def test_other_questions_end_as_they_are(tmp_path):
    entries = [prompt("fix the failing test in test_setup.py"), answer("Fixed.")]
    assert blocked(run(tmp_path, entries)) is None


def test_the_question_is_what_the_user_typed_not_what_the_app_wrote(tmp_path):
    app = "<task-notification>The ServiceNow index build finished.</task-notification>"
    assert blocked(run(tmp_path, [prompt(app), answer("Noted.")])) is None


def test_a_turn_the_user_did_not_start_ends_as_it_is(tmp_path):
    """A skill's text, a summary after compaction, another session's message: the app wrote
    them, and a session about ServiceNow work mentions ServiceNow in nearly all of them."""
    for marks in (
        {"isMeta": True},
        {"isCompactSummary": True},
        {"origin": {"kind": "peer", "from": "local_1"}},
        {"origin": {"kind": "task-notification"}},
    ):
        entries = [prompt(QUESTION), answer("..."), prompt(QUESTION, **marks), answer("Done.")]
        assert blocked(run(tmp_path, entries)) is None, marks


def test_a_turn_that_did_other_work_is_not_sent_back(tmp_path):
    """Work on ServiceNow code names ServiceNow without asking how it works; only an answer
    given straight from memory, with no tool at all, is sent back."""
    entries = [prompt(QUESTION), call("Bash", 1), result(1, "ok"), answer("Ran the build.")]
    assert blocked(run(tmp_path, entries)) is None


def test_it_sends_back_once_and_never_loops(tmp_path):
    entries = [prompt(QUESTION), answer("Use a UI policy.")]
    assert blocked(run(tmp_path, entries, payload={"stop_hook_active": True})) is None


def test_off_switch(tmp_path):
    entries = [prompt(QUESTION), answer("Use a UI policy.")]
    assert blocked(run(tmp_path, entries, SNOW_DOCS_STOP_HOOK="off")) is None


def test_a_question_with_non_ascii_text_is_read_as_utf_8(tmp_path):
    entries = [
        prompt("Hvordan gjør jeg et felt obligatorisk i ServiceNow? 👍"),
        answer("UI policy."),
    ]
    out = run(tmp_path, entries, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    assert blocked(out) is not None


def test_without_the_docs_installed_it_sends_nothing_back(tmp_path):
    """Sent back to tools that are not there, Claude could only fail again."""
    home = tmp_path / "home"
    home.mkdir()
    transcript = tmp_path / "session.jsonl"
    entries = [prompt(QUESTION), answer("Use a UI policy.")]
    transcript.write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")
    env = {"HOME": str(home), "APPDATA": str(home), "PATH": os.environ["PATH"]}
    env.update({k: os.environ[k] for k in ("SYSTEMROOT",) if k in os.environ})
    out = subprocess.run(
        [sys.executable, "-S", str(SCRIPT)],  # a Python without the docs package
        input=json.dumps({"hook_event_name": "Stop", "transcript_path": str(transcript)}).encode(),
        capture_output=True,
        env=env,
        timeout=30,
        check=False,
    )
    assert out.returncode == 0 and out.stdout == b"", out.stderr


def test_bad_input_and_a_missing_transcript_end_the_turn(tmp_path):
    for stdin in (
        b"",
        b"not json",
        b"[1]",
        json.dumps({"transcript_path": str(tmp_path / "no")}).encode(),
    ):
        out = subprocess.run(
            [sys.executable, str(SCRIPT)], input=stdin, capture_output=True, timeout=30, check=False
        )
        assert out.returncode == 0 and out.stdout == b"", (stdin, out.stderr)


def test_the_hook_is_wired_to_stop():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
    (entry,) = hooks["Stop"]
    command = entry["hooks"][0]
    assert command["command"] == "uv"
    assert command["args"][-1] == "hooks/servicenow_stop.py"
    assert "--no-sync" in command["args"]  # a hook never starts a download


def test_readme_tells_what_sends_an_answer_back_and_how_to_turn_it_off():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "**Answers from the docs, enforced.**" in readme
    assert "SNOW_DOCS_STOP_HOOK=off" in readme
    assert "the two hooks" not in readme and "**Two hooks**" not in readme

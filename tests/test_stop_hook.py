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


def result(n: int, text: str, is_error: bool | None = None) -> dict:
    block = {
        "type": "tool_result",
        "tool_use_id": f"t{n}",
        "content": [{"type": "text", "text": text}],
    }
    if is_error is not None:
        block["is_error"] = is_error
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


# --- Steps from the docs without a card are sent back once ---

READ = "mcp__ServiceNow_Docs__snow_docs_read"
SUMMARY = "mcp__ServiceNow_Docs__snow_docs_summary"
HOWTO = "How do I create an SLA definition in ServiceNow?"
STEPS = (
    "1. Navigate to **SLA Definitions**.\n"
    "2. Select **New**.\n"
    "3. Fill in **Name** and **Duration type**."
)


def card_reason() -> str:
    import importlib.util

    spec = importlib.util.spec_from_file_location("servicenow_stop", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.REASON_CARD


def agent(n: int, subagent_type: str) -> dict:
    block = {
        "type": "tool_use",
        "id": f"t{n}",
        "name": "Agent",
        "input": {"subagent_type": subagent_type, "prompt": "x"},
    }
    return {"type": "assistant", "message": {"content": [block]}}


def test_steps_after_a_read_without_a_card_are_sent_back(tmp_path):
    entries = [prompt(HOWTO), call(READ, 1), docs_result(1), answer(STEPS)]
    reason = blocked(run(tmp_path, entries))
    assert reason == card_reason() and "snow_docs_summary" in reason
    assert "leave a value empty" in reason and "Do not repeat the steps" in reason


def test_steps_with_a_card_end(tmp_path):
    entries = [
        prompt(HOWTO),
        call(READ, 1),
        docs_result(1),
        call(SUMMARY, 2),
        # Claude Code keeps a structured result as its JSON
        result(2, json.dumps({"ok": True, "message": "Showing the card 'X' to the user."})),
        answer(STEPS),
    ]
    assert blocked(run(tmp_path, entries)) is None
    entries[4] = result(2, "Showing the card 'Create an SLA definition' to the user.")
    assert blocked(run(tmp_path, entries)) is None


def test_a_numbered_explanation_with_bold_terms_ends(tmp_path):
    """Explaining things often heads each line with its term in bold: that is no task."""
    said = (
        "1. **Business rules** run on the server.\n"
        "2. **Client scripts** run in the browser.\n"
        "3. **UI policies** set fields without code."
    )
    entries = [prompt(HOWTO), call(READ, 1), docs_result(1), answer(said)]
    assert blocked(run(tmp_path, entries)) is None


def test_the_card_reason_lets_an_answer_with_no_task_end():
    assert "If the answer tells no task to do in the instance" in card_reason()


def test_a_refused_card_is_no_card(tmp_path):
    refused = json.dumps({"ok": False, "message": "Every step needs a source."})
    entries = [
        prompt(HOWTO),
        call(READ, 1),
        docs_result(1),
        call(SUMMARY, 2),
        result(2, refused),
        answer(STEPS),
    ]
    assert blocked(run(tmp_path, entries)) == card_reason()


def test_steps_from_the_researcher_count(tmp_path):
    entries = [
        prompt(HOWTO),
        agent(1, "servicenow-docs:servicenow-docs-researcher"),
        result(1, "Navigate to SLA Definitions [x]."),
        answer(STEPS),
    ]
    assert blocked(run(tmp_path, entries)) == card_reason()


def test_a_numbered_explanation_after_a_read_ends(tmp_path):
    entries = [
        prompt(HOWTO),
        call(READ, 1),
        docs_result(1),
        answer("1. It is fast.\n2. It is cheap.\n3. It is simple."),
    ]
    assert blocked(run(tmp_path, entries)) is None


def test_steps_after_a_search_alone_end(tmp_path):
    entries = [prompt(HOWTO), call(SEARCH, 1), docs_result(1), answer(STEPS)]
    assert blocked(run(tmp_path, entries)) is None


def test_the_card_check_sends_back_once(tmp_path):
    entries = [prompt(HOWTO), call(READ, 1), docs_result(1), answer(STEPS)]
    assert blocked(run(tmp_path, entries, payload={"stop_hook_active": True})) is None


def test_the_card_check_is_off_with_the_hook(tmp_path):
    entries = [prompt(HOWTO), call(READ, 1), docs_result(1), answer(STEPS)]
    assert blocked(run(tmp_path, entries, SNOW_DOCS_STOP_HOOK="off")) is None


def test_a_list_of_questions_to_ask_is_not_an_answer(tmp_path):
    """Asked for questions to test the docs with, Claude answers with questions, not facts:
    nothing in it rests on the docs, so it is not sent back."""
    ask = (
        "La oss teste mcpen litt mer. Kom med noen mer konkrete spørsmål skrevet i mer naturlig "
        "språk og måten mennesker faktisk spør servicenow spørsmål"
    )
    said = (
        "Her er spørsmål skrevet slik folk faktisk spør.\n\n"
        "**Oppsett (bør ende med kort)**\n"
        "- «kunden vil at P1 incidents skal være løst innen 4 timer. hvordan setter jeg opp det?»\n"
        "- «hvordan får jeg til at caller får mail når incidenten deres blir resolved»\n\n"
        "**Forklaring**\n"
        "- «hvorfor endrer ikke prioriteten seg når jeg endrer urgency på en incident?»\n"
        "- “funker ui policies i service portal eller bare i classic?”\n"
        '- "can you have several assignment groups on one incident?"\n\n'
        "Hva du bør se etter:\n"
        "- **Kortet:** får de vage spørsmålene skjema?\n"
    )
    assert blocked(run(tmp_path, [prompt(ask), answer(said)])) is None


def test_an_answer_that_quotes_a_line_or_two_is_still_checked(tmp_path):
    """A quote or two in an answer from memory does not make it a list of questions."""
    said = (
        "Use a UI policy:\n"
        "- Set **Mandatory** to true on the field.\n"
        "- «Run scripts» is not needed for this.\n"
        "- Save the policy and reload the form.\n"
    )
    assert blocked(run(tmp_path, [prompt(QUESTION), answer(said)]))


def test_a_card_result_another_hook_rewrote_counts_as_drawn(tmp_path):
    """Another plugin's hook (context-mode) may put a stand-in in place of a large result.
    The hook cannot tell what the card said, so it does not send Claude back to draw it again."""
    stand_in = (
        'mcp__plugin_context-mode_context-mode__ctx_search({queries:["mcp__ServiceNow_Docs__'
        'snow_docs_summary"], source:"s4"}) (6913 B); queries:[""] is in order.'
    )
    entries = [
        prompt(HOWTO),
        call(READ, 1),
        docs_result(1),
        call(SUMMARY, 2),
        result(2, stand_in),
        answer(STEPS),
    ]
    assert blocked(run(tmp_path, entries)) is None


def test_a_refused_card_marked_as_an_error_is_not_drawn(tmp_path):
    entries = [
        prompt(HOWTO),
        call(READ, 1),
        docs_result(1),
        call(SUMMARY, 2),
        result(2, "A card holds at most 12 steps.", is_error=True),
        answer(STEPS),
    ]
    assert blocked(run(tmp_path, entries)) == card_reason()


def test_a_refused_card_without_its_error_mark_is_not_drawn(tmp_path):
    """The server's text for a refused card says so first; for a drawn one, 'Showing the card'."""
    entries = [
        prompt(HOWTO),
        call(READ, 1),
        docs_result(1),
        call(SUMMARY, 2),
        result(2, "The card was not shown: A step shows at most 8 fields."),
        answer(STEPS),
    ]
    assert blocked(run(tmp_path, entries)) == card_reason()


def test_a_card_result_marked_is_error_false_counts_as_drawn(tmp_path):
    entries = [
        prompt(HOWTO),
        call(READ, 1),
        docs_result(1),
        call(SUMMARY, 2),
        result(2, '{"ok":true,"message":"Showing the card..."}', is_error=False),
        answer(STEPS),
    ]
    assert blocked(run(tmp_path, entries)) is None

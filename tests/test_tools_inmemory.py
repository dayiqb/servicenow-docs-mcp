"""The MCP surface, driven through the SDK's in-memory client against fixture indexes.

Exercises the same server object the stdio entry point serves, without a process: tool
registration + annotations, the prompt, server instructions, both releases, and each tool
while setup is still going. Real transport is covered by test_stdio_noise.py.

Driven from sync tests via anyio.run on purpose: pytest-asyncio would fight the anyio
plugin the mcp SDK already brings.
"""

from __future__ import annotations

import json
import sqlite3

import anyio
import pytest
from conftest import check_mark, fake_models_on_disk, install_index, make_entry
from mcp import Client

from snow_docs_mcp import config, setup
from snow_docs_mcp.server import ANSWER_RULES, compact, mcp


@pytest.fixture
def ready(monkeypatch, fixture_db, fake_models):
    """australia installed + models on disk; nothing downloads."""
    monkeypatch.setattr(setup, "start", lambda: None)
    monkeypatch.setattr(config, "BUILTIN_ENTRIES", {"australia": make_entry()})
    monkeypatch.delenv("SNOW_DOCS_INDEX_URL", raising=False)
    conn = sqlite3.connect(fixture_db)  # give one page a canonical_url, as newer docs have
    conn.execute(
        "UPDATE documents SET content = replace(content, 'title: Incident management', "
        "'title: Incident management' || char(10) || "
        "'canonical_url: https://www.servicenow.com/docs/r/incident.html') "
        "WHERE file_path = 'markdown/itsm/incident.md'"
    )
    conn.commit()
    conn.close()
    install_index(fixture_db, config.BUILTIN_ENTRIES["australia"])
    fake_models_on_disk()
    return fake_models


@pytest.fixture
def nothing_installed(monkeypatch, fake_models):
    monkeypatch.setattr(setup, "start", lambda: None)
    monkeypatch.setattr(setup, "request", lambda release: None)


def _raw(name: str, args: dict | None = None):
    async def go():
        async with Client(mcp) as client:
            return await client.call_tool(name, args or {})

    return anyio.run(go)


def _call(name: str, args: dict | None = None):
    return check_mark(name, _raw(name, args))


def _tools():
    async def go():
        async with Client(mcp) as client:
            return (await client.list_tools()).tools

    return anyio.run(go)


TITLES = {
    "snow_docs_search": "Search docs",
    "snow_docs_read": "Read section",
    "snow_docs_compare": "Compare releases",
    "snow_docs_api": "Look up API",
    "snow_docs_check_script": "Check script",
    "snow_docs_sdk_status": "SDK status",
    "snow_docs_sdk_explain": "Explain SDK",
    "snow_docs_browse": "Browse docs",
    "snow_docs_open": "Open page",
    "snow_docs_summary": "Show task card",
    "snow_docs_status": "Docs status",
}


def test_every_tool_has_its_title() -> None:
    assert {t.name: t.title for t in _tools()} == TITLES


def test_only_search_is_loaded_up_front() -> None:
    loaded = [t.name for t in _tools() if (t.meta or {}).get("anthropic/alwaysLoad") is True]
    assert loaded == ["snow_docs_search"]


def test_instructions_and_descriptions_fit_claude_codes_cut() -> None:
    # Claude Code cuts server instructions and tool descriptions at 4,096 characters.
    too_long = {t.name: len(t.description) for t in _tools() if len(t.description) > 4096}
    assert len(ANSWER_RULES) <= 4096, len(ANSWER_RULES)
    assert not too_long, too_long


def test_surface_tools_annotations_prompt_and_instructions(ready) -> None:
    async def go():
        async with Client(mcp) as client:
            return (
                await client.list_tools(),
                await client.list_prompts(),
                await client.get_prompt("answer", {"question": "How do SLAs pause?"}),
            )

    tools, prompts, prompt = anyio.run(go)
    assert sorted(t.name for t in tools.tools) == [
        "snow_docs_api",
        "snow_docs_browse",
        "snow_docs_check_script",
        "snow_docs_compare",
        "snow_docs_open",
        "snow_docs_read",
        "snow_docs_sdk_explain",
        "snow_docs_sdk_status",
        "snow_docs_search",
        "snow_docs_status",
        "snow_docs_summary",
    ]
    for tool in tools.tools:
        hints = tool.annotations.model_dump(exclude_none=True)
        assert hints.get("read_only_hint") is True, (tool.name, hints)
        assert hints.get("open_world_hint") is False, (tool.name, hints)
        assert tool.description and len(tool.description) > 60, tool.name
    search = next(t for t in tools.tools if t.name == "snow_docs_search")
    assert "release" in search.input_schema["properties"]
    assert [p.name for p in prompts.prompts] == ["answer", "upgrade_review", "setup_checklist"]
    text = prompt.messages[0].content.text
    assert "How do SLAs pause?" in text and "Cite every factual claim" in text
    assert "australia" in ANSWER_RULES and "brazil" in ANSWER_RULES


def test_search_then_read_round_trip(ready) -> None:
    ready.query_vectors["incident lifecycle"] = {0: 1.0, 1: 0.5}
    ready.rerank_scores = {"lifecycle": 3.0, "priority": 1.0}
    res = _call("snow_docs_search", {"query": "incident lifecycle", "limit": 2})
    assert res["ok"] is True, res
    assert res["release"] == "australia" and res["snapshot"] == "2026-05-15"
    hit = res["hits"][0]
    assert hit["id"] == "australia:markdown/itsm/incident.md::Incident management > States"
    assert hit["page_title"] == "Incident management" and hit["product"] == "itsm"
    assert hit["url"] == "https://www.servicenow.com/docs/r/incident.html"
    assert "Describes the incident lifecycle" not in hit["snippet"], "context line leaked"
    assert "New, In Progress" in hit["snippet"]

    read = _call("snow_docs_read", {"id": hit["id"]})
    assert read["ok"] is True, read
    assert "close automatically after 7 days" in read["content"]
    assert read["url"] == hit["url"]
    # ids without the release prefix (older citations) still read from the default release
    old_style = _call("snow_docs_read", {"id": "markdown/itsm/incident.md::"})
    assert old_style["ok"] is True and old_style["id"].startswith("australia:")


def test_product_filter_and_unknown_product(ready) -> None:
    res = _call("snow_docs_search", {"query": "case", "product": "hr", "limit": 5})
    assert res["ok"] and {h["product"] for h in res["hits"]} == {"hr"}
    bad = _call("snow_docs_search", {"query": "case", "product": "itsn"})
    assert bad["ok"] is False and "Did you mean: itsm" in bad["message"]
    assert "hr, itsm" in bad["message"]


def test_limit_is_clamped_and_said(ready) -> None:
    res = _call("snow_docs_search", {"query": "incident", "limit": 99})
    assert res["ok"] and len(res["hits"]) == 6
    assert "limit adjusted to 20" in res["message"]


def test_empty_query_and_unknown_release(ready) -> None:
    assert _call("snow_docs_search", {"query": "   "})["ok"] is False
    res = _call("snow_docs_search", {"query": "x", "release": "tokyo"})
    assert res["ok"] is False and "australia, brazil" in res["message"]
    bad_id = _call("snow_docs_read", {"id": "tokyo:markdown/a.md::B"})
    assert bad_id["ok"] is False and "Unknown release" in bad_id["message"]
    garbage = _call("snow_docs_read", {"id": "incident states"})
    assert garbage["ok"] is False and "not a docs id" in garbage["message"]


def test_brazil_not_published_yet_is_explained(ready, monkeypatch) -> None:
    monkeypatch.setattr(setup, "request", lambda release: None)
    setup._set("brazil", "unavailable", "No brazil docs index has been published yet.")
    res = _call("snow_docs_search", {"query": "incident", "release": "brazil"})
    assert res["ok"] is False and "No brazil docs index" in res["message"]


def test_status_says_when_the_release_setting_names_no_release(ready, monkeypatch) -> None:
    monkeypatch.setenv("SNOW_DOCS_RELEASE", "tokyo")
    st = _call("snow_docs_status")
    assert st["default_release"] == "australia" and "tokyo" in st["update_note"]
    monkeypatch.setenv("SNOW_DOCS_RELEASE", " Australia ")  # as a person would write it
    st = _call("snow_docs_status")
    assert st["default_release"] == "australia" and "Release setting" not in st["update_note"]


def test_status_reports_each_release(ready) -> None:
    st = _call("snow_docs_status")
    assert st["ok"] is True and st["default_release"] == "australia" and st["models"] == "ready"
    by = {r["release"]: r for r in st["releases"]}
    assert by["australia"]["state"] == "ready" and by["australia"]["snapshot"] == "2026-05-15"
    assert by["australia"]["chunks"] == 6
    assert by["brazil"]["state"] == "not_installed"
    assert st["data_folder"] == str(config.data_home())


def test_tools_explain_setup_in_progress(nothing_installed) -> None:
    setup._set("australia", "downloading", "Downloading the australia docs index (22%).", 0.22)
    res = _call("snow_docs_search", {"query": "incident"})
    assert res["ok"] is False and "still being set up" in res["message"] and "22%" in res["message"]
    read = _call("snow_docs_read", {"id": "australia:markdown/itsm/incident.md::"})
    assert read["ok"] is False and "still being set up" in read["message"]
    st = _call("snow_docs_status")
    assert st["ok"] is False
    assert {r["release"]: r["state"] for r in st["releases"]}["australia"] == "downloading"


def test_models_missing_is_explained(ready, monkeypatch) -> None:
    import shutil

    monkeypatch.setattr(setup, "request", lambda release: None)
    shutil.rmtree(config.models_dir())
    res = _call("snow_docs_search", {"query": "incident"})
    assert res["ok"] is False and "search models" in res["message"]


def test_setup_errors_are_shown_verbatim(nothing_installed) -> None:
    setup._set("australia", "error", "Setup failed: not enough free disk space in /x.")
    res = _call("snow_docs_search", {"query": "incident"})
    assert res["ok"] is False and res["message"].startswith("Setup failed: not enough")


def test_lifespan_starts_setup(monkeypatch, fake_models) -> None:
    started = []
    monkeypatch.setattr(setup, "start", lambda: started.append(True))
    monkeypatch.setattr(setup, "request", lambda release: None)
    _call("snow_docs_status")
    assert started, "connecting a client must kick off setup"


# --- review round 4 ---------------------------------------------------------------------


def _drop(entry) -> None:
    config.index_file(entry).unlink()
    config.marker_file(entry).unlink()


def test_a_search_survives_a_snapshot_switch_mid_search(ready, fixture_db, monkeypatch) -> None:
    from snow_docs_mcp import server

    old = config.BUILTIN_ENTRIES["australia"]
    new = make_entry(snapshot="2026-10-01", gz_sha="bb" * 32)
    real, calls = server.run_search, []

    def switching(db, *args, **kwargs):
        if not calls:  # another Claude app installs a newer snapshot and deletes this one
            install_index(fixture_db, new)
            _drop(old)
        calls.append(db)
        return real(db, *args, **kwargs)

    monkeypatch.setattr(server, "run_search", switching)
    res = _call("snow_docs_search", {"query": "incident"})
    assert res["ok"] is True and res["hits"] and res["snapshot"] == "2026-10-01"
    assert calls == [config.index_file(old), config.index_file(new)]


def test_an_index_that_disappears_mid_search_is_reported_plainly(ready, monkeypatch) -> None:
    from snow_docs_mcp import server

    monkeypatch.setattr(setup, "request", lambda release: None)
    setup._set("australia", "ready", "Ready.", 1.0)
    real = server.run_search

    def vanishing(db, *args, **kwargs):
        _drop(config.BUILTIN_ENTRIES["australia"])
        return real(db, *args, **kwargs)

    monkeypatch.setattr(server, "run_search", vanishing)
    res = _call("snow_docs_search", {"query": "incident"})
    assert res["ok"] is False and "missing" in res["message"]
    assert "Ready." not in res["message"] and "first use" not in res["message"]


def test_search_and_status_report_the_index_actually_used(ready, fixture_db, tmp_path) -> None:
    # latest.json rolled back to the 2026-05-15 build; a newer one is still on disk
    newer_db = tmp_path / "newer.db"
    newer_db.write_bytes(fixture_db.read_bytes())
    conn = sqlite3.connect(newer_db)
    conn.execute("UPDATE meta SET value = '99' WHERE key = 'chunk_count'")
    conn.commit()
    conn.close()
    install_index(newer_db, make_entry(snapshot="2026-10-01", gz_sha="bb" * 32))
    old = config.BUILTIN_ENTRIES["australia"]
    setup._apply_latest(
        {
            "schema": 1,
            "indexes": {
                "australia": {
                    "snapshot": old.snapshot,
                    "url": "http://127.0.0.1:9/x.db.gz",
                    "gz_sha256": old.gz_sha256,
                }
            },
        }
    )
    assert _call("snow_docs_search", {"query": "incident"})["snapshot"] == "2026-05-15"
    au = {r["release"]: r for r in _call("snow_docs_status")["releases"]}["australia"]
    assert au["snapshot"] == "2026-05-15" and au["chunks"] == 6


def test_a_failed_model_download_is_named_in_search(ready, monkeypatch) -> None:
    import shutil

    monkeypatch.setattr(setup, "request", lambda release: None)
    shutil.rmtree(config.models_dir())
    setup._set("models", "error", "The search models could not be downloaded: proxy said no")
    setup._set("australia", "error", "Setup failed: proxy said no. It retries...")
    res = _call("snow_docs_search", {"query": "incident"})
    assert res["ok"] is False and "search models could not be downloaded" in res["message"]


def test_the_old_snapshots_memory_is_freed_after_a_switch(ready, fixture_db) -> None:
    from snow_docs_mcp import store

    old = config.BUILTIN_ENTRIES["australia"]
    assert _call("snow_docs_search", {"query": "incident"})["ok"]
    assert str(config.index_file(old).resolve()) in store._matrix_cache
    new = make_entry(snapshot="2026-10-01", gz_sha="bb" * 32)
    install_index(fixture_db, new)  # the old file stays (e.g. Windows refused the delete)
    assert _call("snow_docs_search", {"query": "incident"})["snapshot"] == "2026-10-01"
    assert list(store._matrix_cache) == [str(config.index_file(new).resolve())]


def test_status_mentions_a_first_version_index_left_behind(ready) -> None:
    (config.data_home() / "index-2026-05-15.db").write_bytes(b"x")
    assert "index-2026-05-15.db" in _call("snow_docs_status")["update_note"]


# --- feedback round: duplicates and non-English queries -----------------------------------


def _with_duplicates(fixture_db, tmp_path):
    """The fixture plus the two kinds of duplicate seen in real results: a second part of a
    long section (same file and heading, so the same id) and the same page published
    word for word under another product folder."""
    from conftest import CHANGE_DOC, CHUNKS, one_hot

    db = tmp_path / "dups.db"
    db.write_bytes(fixture_db.read_bytes())
    conn = sqlite3.connect(db)
    rows = [
        ("markdown/itsm/incident.md", "Incident management > Priority",
         ("Explains how incident priority is derived.\n\nIncident management > Priority\n\n"
          "Priority part two: the urgency matrix."), 6),
        # the republished copy links differently, as ServiceNow's copies do
        ("markdown/build/change.md", CHUNKS[5][1],
         f"{CHUNKS[5][2]}\n\n{CHUNKS[5][1]}\n\n"
         + CHUNKS[5][3].replace("changes", "[changes](https://raw.githubusercontent.com/x/c.md)"),
         7),
    ]
    for fp, hp, content, i in rows:
        conn.execute(
            "INSERT INTO chunks (file_path, heading_path, content, byte_offset, embedding) "
            "VALUES (?, ?, ?, 0, ?)",
            (fp, hp, content, one_hot(i).tobytes()),
        )
    conn.execute("INSERT INTO documents VALUES (?, ?)", ("markdown/build/change.md", CHANGE_DOC))
    conn.commit()
    conn.close()
    install_index(db, config.BUILTIN_ENTRIES["australia"])


def test_duplicate_passages_are_collapsed_and_the_limit_still_filled(
    ready, fixture_db, tmp_path
) -> None:
    _with_duplicates(fixture_db, tmp_path)
    ready.query_vectors["priority change"] = {1: 1.0, 6: 0.9, 5: 0.8, 7: 0.7, 0: 0.1}
    ready.rerank_scores.update(
        {"calculated from impact": 10.0, "Priority part two": 9.0, "zebrafish": 8.0, "": 1.0}
    )
    res = _call("snow_docs_search", {"query": "priority change", "limit": 3})
    ids = [h["id"] for h in res["hits"]]
    assert len(ids) == 3 and len(set(ids)) == 3, ids
    assert ids[0] == "australia:markdown/itsm/incident.md::Incident management > Priority"
    change_pages = [i for i in ids if i.endswith("::Change > Approval")]
    assert len(change_pages) == 1, "the same page under two product folders is shown once"
    assert "weak" not in res["message"]


def test_a_copy_under_a_numbered_file_name_is_shown_once(ready, fixture_db, tmp_path) -> None:
    """ServiceNow publishes some pages twice in one folder, the copy's file name ending in -1
    (create-article-feedback-agent.md and create-article-feedback-agent-1.md took four of eight
    places, 2026-12-09): the same heading and text count as one page whatever the file name."""
    from conftest import CHUNKS, one_hot

    db = tmp_path / "numbered.db"
    db.write_bytes(fixture_db.read_bytes())
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO chunks (file_path, heading_path, content, byte_offset, embedding) "
        "VALUES (?, ?, ?, 0, ?)",
        ("markdown/itsm/change-1.md", CHUNKS[5][1],
         f"{CHUNKS[5][2]}\n\n{CHUNKS[5][1]}\n\n{CHUNKS[5][3]}", one_hot(7).tobytes()),
    )
    conn.commit()
    conn.close()
    install_index(db, config.BUILTIN_ENTRIES["australia"])
    ready.query_vectors["change approval"] = {5: 1.0, 7: 0.99, 0: 0.1, 1: 0.1}
    res = _call("snow_docs_search", {"query": "change approval", "limit": 3})
    approvals = [h["id"] for h in res["hits"] if h["id"].endswith("::Change > Approval")]
    assert len(approvals) == 1, approvals
    assert len(res["hits"]) == 3


def test_weak_matches_suggest_searching_in_english(ready) -> None:
    ready.rerank_scores[""] = -5.0  # nothing relevant, as for "katalogvariabel"
    res = _call("snow_docs_search", {"query": "katalogvariabel"})
    assert res["ok"] is True and res["hits"]
    assert "look weak" in res["message"] and "English" in res["message"]


def test_the_rules_ask_for_english_queries() -> None:
    assert "English" in ANSWER_RULES and "translate" in ANSWER_RULES


def test_near_copies_count_as_one_but_different_pages_do_not() -> None:
    from snow_docs_mcp.server import SAME_TEXT, _words

    def same(a: str, b: str) -> bool:
        wa, wb = _words(a, None), _words(b, None)
        return len(wa & wb) >= SAME_TEXT * len(wa | wb)

    body = "Business rules run on the server when a record is inserted or updated. " * 3
    copy_a = f"line\n\n---\ntitle: Business rules\nbreadcrumb: [Server-side scripting]\n---\n{body}"
    copy_b = (
        "line\n\n---\ntitle: Business rules\nbreadcrumb: [Build workflows]\n---\n"
        + body.replace("record", "[record](https://raw.githubusercontent.com/x/r.md)")
    )
    assert same(copy_a, copy_b), "header and link targets differ: still the same page"
    hr = "line\n\nHR service delivery lets employees open cases in the employee center."
    itsm = "line\n\nIncident management restores normal service operation quickly."
    assert not same(hr, itsm), "two index.md pages with different text stay separate"


# --- feedback round 2: links, model readiness ----------------------------------------------

SOURCE = "https://github.com/ServiceNow/ServiceNowDocs/blob/0ba98cdaf706821d72ff79e92b18adc057e60e29/"


def test_every_hit_links_to_its_page(ready) -> None:
    ready.query_vectors["hr and incidents"] = {1: 1.0, 3: 0.9}
    res = _call("snow_docs_search", {"query": "hr and incidents", "limit": 2})
    urls = {h["id"].split("::")[0].split(":", 1)[1]: h["url"] for h in res["hits"]}
    assert urls["markdown/itsm/incident.md"] == "https://www.servicenow.com/docs/r/incident.html"
    assert urls["markdown/hr/case.md"] == SOURCE + "markdown/hr/case.md", "source link otherwise"
    read = _call("snow_docs_read", {"id": "australia:markdown/hr/case.md::HR case > Create"})
    assert read["url"] == SOURCE + "markdown/hr/case.md"


def test_status_is_not_ok_while_the_models_download(ready) -> None:
    import shutil

    from snow_docs_mcp import setup as s

    shutil.rmtree(config.models_dir())
    for name in s.MODEL_DIRS:  # the first model file arrived, the rest are still coming
        d = config.models_dir() / name / "snapshots" / "abc"
        d.mkdir(parents=True)
        (d / "model.onnx").write_bytes(b"onnx")
    s._set("models", "downloading", "Downloading the search models (one-time, about 1.2 GB).")
    st = _call("snow_docs_status")
    assert st["ok"] is False and "Downloading" in st["models"]
    fake_models_on_disk()
    blob = config.models_dir() / s.MODEL_DIRS[1] / "blobs"
    blob.mkdir()
    (blob / "abc123.incomplete").write_bytes(b"part")
    assert not s.models_on_disk(), "a half-downloaded file means not ready"
    (blob / "abc123.incomplete").unlink()
    assert s.models_on_disk()


def test_upgrade_review_prompt_names_the_product_and_the_steps(ready) -> None:
    async def go():
        async with Client(mcp) as client:
            return await client.get_prompt("upgrade_review", {"product": "Document Intelligence"})

    text = anyio.run(go).messages[0].content.text
    assert text.endswith("Product: Document Intelligence")
    assert "snow_docs_compare" in text and "Australia to Brazil" in text


def test_setup_checklist_prompt_names_the_feature_and_the_steps(ready) -> None:
    async def go():
        async with Client(mcp) as client:
            return await client.get_prompt("setup_checklist", {"feature": "Document Intelligence"})

    text = anyio.run(go).messages[0].content.text
    assert text.endswith("Feature: Document Intelligence") and "snow_docs_browse" in text


def test_a_refused_call_is_marked_as_an_error_and_keeps_its_model(ready) -> None:
    r = _raw("snow_docs_search", {"query": "   "})
    assert r.is_error is True
    assert r.structured_content["ok"] is False and r.structured_content["message"]
    assert r.content[0].text == r.structured_content["message"]


def test_not_ready_is_an_error_but_the_status_report_is_not(nothing_installed) -> None:
    setup._set("australia", "downloading", "Downloading the australia docs index (22%).", 0.22)
    assert _raw("snow_docs_search", {"query": "incident"}).is_error is True
    status = _raw("snow_docs_status")
    assert status.structured_content["ok"] is False and not status.is_error


def test_the_text_is_compact_json_of_the_structured_result(ready) -> None:
    r = _raw("snow_docs_search", {"query": "incident states"})
    assert r.content[0].text == compact(r.structured_content)
    assert json.loads(r.content[0].text) == r.structured_content


def test_compact_json_has_no_padding_and_keeps_non_ascii() -> None:
    assert compact({"a": ["hændelse", 1], "b": {"c": True}}) == '{"a":["hændelse",1],"b":{"c":true}}'

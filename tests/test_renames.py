"""Renamed terms: "New (formerly Old)" pairs the docs state, and the ones a query uses."""

from __future__ import annotations

import sqlite3

from snow_docs_mcp.renames import Rename, named_in, pairs_in


def test_a_name_and_its_former_name_are_found():
    assert pairs_in("Operational Sustainability Management (formerly ESG Management) helps") == [
        ("ESG Management", "Operational Sustainability Management")
    ]
    assert pairs_in(
        "**Enterprise Architecture** (formerly known as Application Portfolio Management)"
    ) == [("Application Portfolio Management", "Enterprise Architecture")]
    assert pairs_in("ServiceNow Cloud Observability (formerly Lightstep)") == [
        ("Lightstep", "ServiceNow Cloud Observability")
    ]
    assert pairs_in(
        "the External Organization (formerly External business location (EBL)) table"
    ) == [("External business location", "External Organization")]


def test_sentence_fragments_are_not_names():
    assert pairs_in("You can activate response templates (formerly templated snippets).") == []
    assert pairs_in("Create an external organization (formerly external business location).") == []
    assert pairs_in("The value set previously (formerly 5) is kept.") == []


def test_a_sentence_opening_word_is_not_part_of_the_name():
    assert pairs_in("Use Service Exchange (formerly Service Bridge) to") == [
        ("Service Bridge", "Service Exchange")
    ]


def test_combined_from_a_release_note_title_is_dropped():
    assert pairs_in("Combined Service Exchange (formerly Service Bridge) release notes") == [
        ("Service Bridge", "Service Exchange")
    ]
    assert pairs_in("Combined Service Bridge (formerly Service Bridge)") == []


def _r(old, new):
    return Rename(old, new, "markdown/x.md", "X", 0)


def test_a_query_uses_an_old_name_as_whole_words_in_any_case():
    found = [
        _r("ESG", "Operational Sustainability"),
        _r("ESG Management", "Operational Sustainability Management"),
    ]
    assert [r.old for r in named_in("esg management reports", found)] == ["ESG Management"]
    assert named_in("ESGX reports", found) == []
    assert named_in("ESG Management in Operational Sustainability Management", found) == []


def test_renames_are_read_from_the_index_once_per_old_name(fixture_db, tmp_path):
    from snow_docs_mcp import store
    from snow_docs_mcp.renames import renames

    db = tmp_path / "r.db"
    db.write_bytes(fixture_db.read_bytes())
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE chunks SET content = content || ' Service Exchange (formerly Service Bridge) "
        "and Combined Service Exchange (formerly Service Bridge).' "
        "WHERE file_path = 'markdown/itsm/change.md'"
    )
    conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
    conn.commit()
    conn.close()
    store.forget(db)
    (r,) = renames(db)
    assert (r.old, r.new, r.file_path) == (
        "Service Bridge",
        "Service Exchange",
        "markdown/itsm/change.md",
    )
    assert renames(fixture_db) == ()  # the fixture as shipped states no rename

"""Renamed terms: the names the docs say replaced older ones ("New (formerly Old)").

A query that uses an old name scores low and gets no warning; the search can say what the
docs call it now. The pairs come only from each release's own docs, so a note can cite the
passage that states the rename.
"""

from __future__ import annotations

import html
import re
import sqlite3
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from snow_docs_mcp import sections, store
from snow_docs_mcp.search import strip_blurb

MAX_WORDS = 6  # a name, not a phrase

# "(formerly X)", "(formerly known as X)", "(previously called X)"; X ends at ")" or at a
# nested "(", as in "(formerly External business location (EBL))"
_FORMERLY = re.compile(
    r"\(\s*(?:formerly|previously)(?:\s+(?:known\s+as|called|named))?\s+([^()]+?)\s*[()]",
    re.IGNORECASE,
)
# small words inside a name: "Register Member at External Organization", "ACE Load Balancer
# by SSH"; at the start of a run they are dropped. Not "to": it sits between two names, as in
# "migration from Edge Encryption to Field Encryption (formerly ...)"
_JOINING = frozenset({"and", "of", "for", "&", "at", "by", "on", "in", "with"})
# words that open a sentence or a heading, not a name: "Use Service Exchange (formerly ...)",
# "Integrating Operational Sustainability Management (formerly ESG) with ...". A whole-word
# list, kept short: a name may itself start with a word ending in -ing ("Billing").
_OPENERS = frozenset(
    {"use", "create", "configure", "set", "add", "open", "select", "navigate", "see", "you"}
    | {"the", "a", "an", "this", "in", "to", "for", "with", "while", "when", "if", "after"}
    | {"before", "from", "versus", "about", "combined", "integrating", "configuring"}
    | {"using", "installing", "upgrading", "migrating", "activating", "creating"}
)
_STOP_END = ".,;:!?)(]["


@dataclass(frozen=True)
class Rename:
    old: str
    new: str
    file_path: str
    heading_path: str
    byte_offset: int
    # the docs still use the old name at least half as often as the new one
    both_used: bool = False


def _name_before(text: str) -> str:
    """The run of name words just before the end of `text`: capitalised, all capitals or
    holding a digit, with joining words inside it; leading sentence words dropped."""
    run: list[str] = []
    for token in reversed(text.split()):
        word = token.strip("'\"")
        if not word or word[-1] in _STOP_END:
            break
        # an opening mark inside the word starts the name: "[AI Admin Center (formerly ...)",
        # "Topic:[Integrating ...", a table cell's "|ACE Load Balancer" or "<td>Network"
        opened = re.split(r"[\[(|>*]", word)[-1]
        if not opened:
            break
        if opened[0].isupper() or opened[0].isdigit() or opened.lower() in _JOINING:
            run.append(opened)
            if opened != word:
                break
            continue
        break
    run.reverse()
    while run and (run[0].lower() in _JOINING or run[0].lower() in _OPENERS):
        run.pop(0)
    return " ".join(run)


def _clean_old(text: str) -> str:
    old = text.strip(" ,.;:'\"")
    return re.sub(r"^(?:the|a|an)\s+", "", old, flags=re.IGNORECASE)


def pairs_in(text: str) -> list[tuple[str, str]]:
    """The (old, new) name pairs a passage states as "New (formerly Old)"."""
    # table cells keep HTML entities: "Insert Discovery Affinity &amp; Cred Aliases"
    text = html.unescape(sections.unescape_markdown(text)).replace("**", "")
    out: list[tuple[str, str]] = []
    for m in _FORMERLY.finditer(text):
        new = _name_before(text[: m.start()])
        old = _clean_old(m.group(1))
        if not new or not old or not old[0].isupper():
            continue
        if not (1 <= len(new.split()) <= MAX_WORDS and 1 <= len(old.split()) <= MAX_WORDS):
            continue
        # a longer or shorter form of one name ("ACE Load Balancer by SSH" for "ACE Load
        # Balancer", "Entra ID" for "Microsoft Entra ID") is not a rename
        if _whole(old, new) or _whole(new, old):
            continue
        out.append((old, new))
    return out


def _whole(phrase: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE) is not None


def _stem(name: str) -> str:
    """A name without the plural -s on its last word: 'Business locations' and 'External
    Business Location' are one name in two forms. An all-capitals word ('AWS') keeps its s."""
    last = name.rsplit(None, 1)[-1]
    if len(last) > 3 and last[-1] in "sS" and last[-2:].lower() != "ss" and not last.isupper():
        return name[:-1]
    return name


def _key(name: str) -> str:
    return _stem(name).casefold()


def _has(name: str, text: str) -> bool:
    """`text` uses `name` as whole words, in any case, singular or plural."""
    stem = re.escape(_stem(name))
    return re.search(rf"(?<!\w){stem}s?(?!\w)", text, re.IGNORECASE) is not None


def named_in(query: str, found: Sequence[Rename], limit: int = 2) -> list[Rename]:
    """The renames whose old name the query uses as whole words, longest old name first;
    none for a query that already has the new name, or whose old name lies inside a longer
    one the query uses."""
    out: list[Rename] = []
    used: list[str] = []  # old names in the query, noted or not
    for r in sorted(found, key=lambda r: len(r.old), reverse=True):
        if not _has(r.old, query) or any(_has(r.old, longer) for longer in used):
            continue
        used.append(r.old)
        if _has(r.new, query) and not _has(r.new, r.old):
            continue
        out.append(r)
        if len(out) == limit:
            break
    return out


_CACHE: dict[str, tuple[Rename, ...]] = {}


_RENAME_WORDS = "formerly OR previously"


def _load(db: str | Path) -> tuple[Rename, ...]:
    # the full-text table finds the few passages that say "formerly"; with the counts below
    # the whole read takes about 0.5 s the first time per index, a LIKE scan 1.8 s for the
    # first step alone. An index without that table states no renames: the search still runs
    context = ", context_chars" if store._context_column(db) else ", NULL"
    conn = store._connect(db)
    try:
        rows = conn.execute(
            f"SELECT file_path, heading_path, byte_offset, content{context} FROM chunks "
            "WHERE rowid IN (SELECT rowid FROM chunks_fts "
            f"WHERE chunks_fts MATCH '{_RENAME_WORDS}') ORDER BY rowid"
        ).fetchall()
        counts: dict[str, Counter[str]] = {}
        cited: dict[tuple[str, str], tuple[int, Rename]] = {}
        for file_path, heading_path, byte_offset, content, context_chars in rows:
            # the machine-written context line is not the docs' own words
            for old, new in pairs_in(strip_blurb(content, context_chars)):
                # one key for a name's singular and plural, the old name's and the new one's
                key = (_key(old), _key(new))
                counts.setdefault(key[0], Counter())[key[1]] += 1
                # cite the shortest passage that states it, so a read shows the rename
                if key not in cited or len(content) < cited[key][0]:
                    cited[key] = (
                        len(content),
                        Rename(old, new, file_path, heading_path, byte_offset),
                    )
        found = [cited[(key, new)][1] for key, new in _winners(counts)]
        # a name renamed again later ("Software Allocations (formerly Software Entitlements)")
        # is not what the older name is called now
        news = {_key(r.new) for r in found}
        out = []
        for r in found:
            if _key(r.old) in news:
                continue
            # passages that use the old name without stating the rename, against the new name's
            old_n = _passages(conn, f"({_forms(r.old)}) NOT ({_RENAME_WORDS})")
            new_n = _passages(conn, _forms(r.new))
            if old_n >= new_n:
                continue  # the docs still call it by the old name; a note would mislead
            out.append(replace(r, both_used=2 * old_n >= new_n))
        return tuple(out)
    except sqlite3.OperationalError:
        return ()
    finally:
        conn.close()


def _winners(counts: dict[str, Counter[str]]) -> list[tuple[str, str]]:
    """Per old name the new name the docs give most often; none when two tie, since the docs
    then do not say which it is."""
    out = []
    for key, c in counts.items():
        top = c.most_common(2)
        if len(top) == 2 and top[0][1] == top[1][1]:
            continue
        out.append((key, top[0][0]))
    return out


def _phrase(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _forms(name: str) -> str:
    """A full-text match for the name in the singular or the plural."""
    stem = _stem(name)
    return f"{_phrase(stem)} OR {_phrase(stem + 's')}"


def _passages(conn, match: str) -> int:
    return conn.execute(
        "SELECT count(*) FROM chunks_fts WHERE chunks_fts MATCH ?", (match,)
    ).fetchone()[0]


def renames(db: str | Path) -> tuple[Rename, ...]:
    """The renames an index's docs state, one per old name, kept for one index per release."""
    return store.per_index(_CACHE, db, _load)

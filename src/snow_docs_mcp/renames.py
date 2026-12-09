"""Renamed terms: the names the docs say replaced older ones ("New (formerly Old)").

A query that uses an old name scores low and gets no warning; the search can say what the
docs call it now. The pairs come only from each release's own docs, so a note can cite the
passage that states the rename.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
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
        if _has(old, new) or _has(new, old):
            continue
        out.append((old, new))
    return out


def _has(phrase: str, text: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, re.IGNORECASE) is not None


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
        if _has(r.new, query):
            continue
        out.append(r)
        if len(out) == limit:
            break
    return out


_CACHE: dict[str, tuple[Rename, ...]] = {}


def _load(db: str | Path) -> tuple[Rename, ...]:
    # the full-text table finds the few passages that say "formerly" in 0.02 s; a LIKE scan
    # of every passage takes 1.8 s
    context = ", context_chars" if store._context_column(db) else ", NULL"
    conn = store._connect(db)
    try:
        rows = conn.execute(
            f"SELECT file_path, heading_path, byte_offset, content{context} FROM chunks "
            "WHERE rowid IN (SELECT rowid FROM chunks_fts "
            "WHERE chunks_fts MATCH 'formerly OR previously') ORDER BY rowid"
        ).fetchall()
    finally:
        conn.close()
    counts: dict[str, Counter[str]] = {}
    first: dict[tuple[str, str], Rename] = {}
    for file_path, heading_path, byte_offset, content, context_chars in rows:
        # the machine-written context line is not the docs' own words
        for old, new in pairs_in(strip_blurb(content, context_chars)):
            counts.setdefault(old.casefold(), Counter())[new] += 1
            first.setdefault(
                (old.casefold(), new), Rename(old, new, file_path, heading_path, byte_offset)
            )
    # per old name the most frequent new name wins; Counter keeps first-seen order on ties
    return tuple(first[(key, c.most_common(1)[0][0])] for key, c in counts.items())


def renames(db: str | Path) -> tuple[Rename, ...]:
    """The renames an index's docs state, one per old name, kept for one index per release."""
    return store.per_index(_CACHE, db, _load)

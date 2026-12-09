"""Measure how snow_docs_search ranks against a graded gold set, before a ranking change ships.

    uv run python scripts/measure_gold.py <gold folder> [--release australia] [--out FILE]

The gold folder is the research spike's `gold/` (not part of this project): `queries.jsonl`
(67 real and written questions) and the newest `qrels.v*.jsonl` (sections graded 0-3 by
`file_path::heading_path`). Each answerable question runs through the search tool's own chain
on this computer's index for the release: hybrid retrieval and the cross-encoder, code names
first, one hit per section, 10 hits. A question asked in Norwegian is searched in its English
gloss, as Claude translates before it searches.

It prints nDCG@5, nDCG@10 and MRR (the first hit graded 2 or more), and with --out writes
every question's hits and grades, so two runs can be compared question by question. A change
is worth keeping when it wins clearly more questions than it loses, not on the mean alone:
with about 60 questions a few points either way is noise.

Measured 2026-12-09 on australia (snapshot 2026-11-06): nDCG@5 0.423, nDCG@10 0.423, MRR
0.683 over 62 questions (a later section of a repeated heading counted since 2.55.2).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

GOOD = 2  # the grade from which a hit answers the question


def doc_key(hit_id: str) -> str:
    """A hit id as the gold set writes it: no release in front, no occurrence at the end."""
    return re.sub(r"::\d+$", "", hit_id.split(":", 1)[1])


def english(question: dict) -> str:
    gloss = re.search(r"gloss=([^;]+)", question.get("notes", ""))
    if "lang=no" in question.get("notes", "") and gloss:
        return gloss.group(1).strip()
    return question["query"]


def _dcg(grades: list[int]) -> float:
    return sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(grades))


def ndcg(keys: list[str], judged: dict[str, int], k: int) -> float:
    ideal = _dcg(sorted(judged.values(), reverse=True)[:k])
    return _dcg([judged.get(key, 0) for key in keys[:k]]) / ideal if ideal else 0.0


def reciprocal_rank(keys: list[str], judged: dict[str, int]) -> float:
    rank = next((i for i, key in enumerate(keys, 1) if judged.get(key, 0) >= GOOD), None)
    return 1 / rank if rank else 0.0


def _newest_qrels(gold: Path) -> Path:
    found = sorted(gold.glob("qrels.v*.jsonl"), key=lambda p: int(re.sub(r"\D", "", p.stem)))
    if not found:
        sys.exit(f"no qrels.v*.jsonl in {gold}")
    return found[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("gold", type=Path, help="the gold set's folder")
    parser.add_argument("--release", default="australia")
    parser.add_argument("--out", type=Path, help="write every question's hits and grades here")
    args = parser.parse_args()

    # the models and the index load only for a run, not for the tests of the scoring above
    from snow_docs_mcp import identifiers, models, setup
    from snow_docs_mcp.search import run_search
    from snow_docs_mcp.server import _distinct_hits

    db = setup.active_index(args.release)
    if db is None:
        sys.exit(f"no {args.release} index on this computer: run a search in Claude first")
    questions = [json.loads(line) for line in (args.gold / "queries.jsonl").open()]
    qrels: dict[str, dict[str, int]] = {}
    for line in _newest_qrels(args.gold).open():
        row = json.loads(line)
        qrels.setdefault(row["q_id"], {})[row["doc_id"]] = row["grade"]

    started = time.time()
    rows = []
    for q in questions:
        if not q.get("expected_answerable", True):
            continue
        text = english(q)
        hits = run_search(db, text, top_k=max(15, models.RERANK_POOL), query_text=text)
        out = _distinct_hits(db, args.release, identifiers.prefer_exact(text, hits), 10)
        keys = [doc_key(h.id) for h in out]
        judged = qrels.get(q["q_id"], {})
        rows.append(
            {
                "q_id": q["q_id"],
                "query": text,
                "hits": keys,
                "grades": [judged.get(key, 0) for key in keys],
                "ndcg5": ndcg(keys, judged, 5),
                "ndcg10": ndcg(keys, judged, 10),
                "rr": reciprocal_rank(keys, judged),
            }
        )
    n = len(rows)
    summary = {
        "release": args.release,
        "index": Path(db).name,
        "questions": n,
        "ndcg5": round(sum(r["ndcg5"] for r in rows) / n, 4),
        "ndcg10": round(sum(r["ndcg10"] for r in rows) / n, 4),
        "mrr": round(sum(r["rr"] for r in rows) / n, 4),
        "seconds": round(time.time() - started, 1),
    }
    if args.out:
        args.out.write_text(json.dumps({"summary": summary, "questions": rows}, indent=1))
    print(json.dumps(summary))


if __name__ == "__main__":
    main()

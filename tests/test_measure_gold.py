"""The ranking measurement against a graded gold set (scripts/measure_gold.py): its scoring."""

from __future__ import annotations

import importlib.util
import pathlib

_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "measure_gold.py"
_spec = importlib.util.spec_from_file_location("measure_gold", _PATH)
measure_gold = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(measure_gold)


def test_a_ranking_in_the_best_order_scores_one_and_a_miss_zero():
    judged = {"a.md::A": 3, "b.md::B": 2, "c.md::C": 1}
    assert measure_gold.ndcg(["a.md::A", "b.md::B", "c.md::C"], judged, 5) == 1.0
    assert measure_gold.ndcg(["x.md::X"], judged, 5) == 0.0
    worse = measure_gold.ndcg(["c.md::C", "b.md::B", "a.md::A"], judged, 5)
    assert 0 < worse < 1


def test_the_first_good_hit_counts_from_grade_two():
    judged = {"a.md::A": 1, "b.md::B": 2}
    assert measure_gold.reciprocal_rank(["a.md::A", "b.md::B"], judged) == 0.5
    assert measure_gold.reciprocal_rank(["a.md::A"], judged) == 0.0


def test_a_hit_id_is_compared_without_its_release_and_occurrence():
    # a later section of the same heading, as search.make_id writes it
    assert measure_gold.doc_key("australia:markdown/x/y.md::Page > Part::2") == (
        "markdown/x/y.md::Page > Part"
    )
    assert measure_gold.doc_key("australia:markdown/x/y.md::Page > Part") == (
        "markdown/x/y.md::Page > Part"
    )
    assert measure_gold.doc_key("brazil:markdown/x/y.md::") == "markdown/x/y.md::"
    assert measure_gold.doc_key("brazil:markdown/x/y.md::::3") == "markdown/x/y.md::"


def test_a_question_in_another_language_is_searched_in_its_english_gloss():
    no = {
        "query": "Hvordan fungerer ui builder?",
        "notes": "source=x; lang=no; gloss=How does UI Builder work?; stress=y",
    }
    en = {"query": "How does UI Builder work?", "notes": "source=x; lang=en"}
    assert measure_gold.english(no) == "How does UI Builder work?"
    assert measure_gold.english(en) == "How does UI Builder work?"

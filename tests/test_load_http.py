"""The hosted-mode load script (scripts/load_http.py): its numbers."""

from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "load_http.py"
_spec = importlib.util.spec_from_file_location("load_http", _PATH)
load_http = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(load_http)


def test_percentiles_interpolate_between_samples() -> None:
    samples = [1.0, 2.0, 3.0, 4.0]
    assert load_http.percentile(samples, 50) == pytest.approx(2.5)
    assert load_http.percentile(samples, 0) == 1.0 and load_http.percentile(samples, 100) == 4.0
    assert load_http.percentile([7.0], 95) == 7.0


def test_percentiles_of_nothing_are_none() -> None:
    assert load_http.percentile([], 50) is None


def test_summary_counts_failures_and_reports_rate() -> None:
    summary = load_http.summarize([0.5, 1.5, 1.0], failures=1, wall_seconds=2.0)
    assert summary["ok"] == 3 and summary["failed"] == 1
    assert summary["p50_s"] == pytest.approx(1.0)
    assert summary["searches_per_hour"] == pytest.approx(3 / 2.0 * 3600)


@pytest.mark.skipif(
    sys.platform == "win32", reason="the load script reads memory with ps (macOS, Linux)"
)
def test_rss_of_this_process_is_read() -> None:
    import os

    assert load_http.rss_mib(os.getpid()) > 1

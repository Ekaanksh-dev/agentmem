"""Tests for benchmark break-even calculation and run filtering."""

import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "benchmark"))

from run_benchmark import compute_break_even, process_runs_file


def test_compute_break_even_positive():
    """Normal case: positive difference gives finite break-even."""
    build_cost = 10000
    conditions = {
        ("baseline", "task_a"): {
            "n": 3, "mean_input_tokens": 5000, "mean_cost_usd": 0.5,
            "mean_files_read": 10.0, "mean_tool_calls": 2.0,
        },
        ("with_tool", "task_a"): {
            "n": 3, "mean_input_tokens": 1000, "mean_cost_usd": 0.1,
            "mean_files_read": 2.0, "mean_tool_calls": 5.0,
        },
    }
    be = compute_break_even(build_cost, conditions)
    assert be is not None
    assert math.isclose(be, 10000 / (5000 - 1000), rel_tol=1e-9)


def test_compute_break_even_zero_diff():
    """Zero difference: returns None (no saving)."""
    conditions = {
        ("baseline", "task_a"): {
            "n": 1, "mean_input_tokens": 1000, "mean_cost_usd": 0.1,
            "mean_files_read": 5.0, "mean_tool_calls": 1.0,
        },
        ("with_tool", "task_a"): {
            "n": 1, "mean_input_tokens": 1000, "mean_cost_usd": 0.1,
            "mean_files_read": 5.0, "mean_tool_calls": 1.0,
        },
    }
    be = compute_break_even(5000, conditions)
    assert be is None


def test_compute_break_even_negative_diff():
    """Negative difference (with_tool costs more): returns None."""
    conditions = {
        ("baseline", "task_a"): {
            "n": 1, "mean_input_tokens": 500, "mean_cost_usd": 0.05,
            "mean_files_read": 2.0, "mean_tool_calls": 1.0,
        },
        ("with_tool", "task_a"): {
            "n": 1, "mean_input_tokens": 800, "mean_cost_usd": 0.1,
            "mean_files_read": 3.0, "mean_tool_calls": 2.0,
        },
    }
    be = compute_break_even(5000, conditions)
    assert be is None


def test_compute_break_even_missing_condition():
    """Missing baseline or with_tool returns None."""
    conditions = {
        ("baseline", "task_a"): {
            "n": 1, "mean_input_tokens": 1000, "mean_cost_usd": 0.1,
            "mean_files_read": 5.0, "mean_tool_calls": 1.0,
        },
    }
    be = compute_break_even(5000, conditions)
    assert be is None


def test_process_runs_file_discards_empty_diff():
    """Runs with diff_nonempty=false are discarded and counted."""
    runs = {
        "runs": [
            {"condition": "baseline", "task": "t1", "input_tokens": 1000,
             "cost_usd": 0.1, "files_read": 5, "tool_calls": 1,
             "api_seconds": 10, "diff_nonempty": True},
            {"condition": "baseline", "task": "t1", "input_tokens": 2000,
             "cost_usd": 0.2, "files_read": 10, "tool_calls": 2,
             "api_seconds": 20, "diff_nonempty": False},
            {"condition": "with_tool", "task": "t1", "input_tokens": 500,
             "cost_usd": 0.05, "files_read": 2, "tool_calls": 3,
             "api_seconds": 5, "diff_nonempty": True},
        ]
    }
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(runs, f)
        path = f.name
    try:
        result = process_runs_file(path)
        assert result["discarded"] == 1
        baseline_stats = result["conditions"][("baseline", "t1")]
        assert baseline_stats["n"] == 1
        assert baseline_stats["mean_input_tokens"] == 1000.0
        with_tool_stats = result["conditions"][("with_tool", "t1")]
        assert with_tool_stats["n"] == 1
        assert with_tool_stats["mean_input_tokens"] == 500.0
    finally:
        os.unlink(path)


def test_process_runs_file_none():
    """No runs file returns empty conditions and 0 discarded."""
    result = process_runs_file(None)
    assert result["conditions"] == {}
    assert result["discarded"] == 0


if __name__ == "__main__":
    import traceback

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        try:
            t()
            print(f"PASS {t.__name__}")
        except Exception:
            failed += 1
            print(f"FAIL {t.__name__}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} benchmark tests passed")
    sys.exit(1 if failed else 0)

"""Run the agentmem benchmark: honest cost/payback measurement.

Measures the real one-time cost of building agentmem memory for a project,
the per-session overview token cost, and computes a payback break-even from
measured agent runs supplied via --runs-file.

Usage:
    python benchmark/run_benchmark.py --project <path> --runs-file <path>
    python benchmark/run_benchmark.py --help
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from agentmem import db, scanner, summarizer, tools
from agentmem.summarizer import _count_tokens

# PRICING ASSUMPTIONS — these are NOT measured values. Update them before
# quoting dollar figures (Gemini and Claude per-1M-input-token prices).
GEMINI_PRICE_PER_MILLION_TOKENS = 0.35   # USD per 1 million tokens (assumption)
CLAUDE_PRICE_PER_MILLION_TOKENS = 3.00   # USD per 1 million tokens (assumption)


def build_memory(project: str) -> dict:
    """Build agentmem memory for *project* and return build-cost info.

    Returns a dict with keys:
        mode            "gemini" or "fallback"
        build_cost_tokens  sum of llm_tokens metrics from refresh
        files_indexed   number of files in DB
        overview_tokens tokens in get_overview() output
        source_tokens   total tokens of all source files in the project
        module_tokens   tokens of one get_module call for the largest module
        largest_module  name of the largest module (by file count)
        overview_source_ratio  overview tokens / source tokens
    """
    root = tempfile.mkdtemp(prefix="agentmem-bench-")
    try:
        conn = db.connect(root)
        try:
            result = tools.refresh(conn, project)
        finally:
            conn.close()

        conn = db.connect(root)
        try:
            token_rows = conn.execute(
                "SELECT detail FROM metrics WHERE event = 'llm_tokens'"
            ).fetchall()
            build_cost = 0
            for r in token_rows:
                try:
                    build_cost += int(r["detail"].rsplit(":", 1)[-1])
                except (ValueError, IndexError):
                    continue

            files_indexed = conn.execute(
                "SELECT COUNT(*) AS n FROM files"
            ).fetchone()["n"]

            # Static comparison: re-reading all source files vs one MCP read.
            source_tokens = 0
            for f in scanner.scan_project(project):
                try:
                    source_tokens += _count_tokens(
                        (Path(project) / f["path"]).read_text(
                            encoding="utf-8", errors="replace"))
                except OSError:
                    continue

            module_sizes: dict[str, int] = {}
            for r in conn.execute("SELECT path FROM files").fetchall():
                m = r["path"].rpartition("/")[0] or "(root)"
                module_sizes[m] = module_sizes.get(m, 0) + 1
            largest_module = max(module_sizes, key=module_sizes.get)
            module_tokens = _count_tokens(tools.get_module(conn, largest_module))

            # Measure overview token cost
            conn2 = db.connect(root)
            try:
                overview_text = tools.get_overview(conn2)
            finally:
                conn2.close()
            overview_tokens = _count_tokens(overview_text)

            # Determine mode from the persisted project meta (set by
            # summarize_project), falling back when no LLM was used.
            mode = db.get_meta(conn, "project_mode") or "fallback"
        finally:
            conn.close()

        ratio = (overview_tokens / source_tokens) if source_tokens else 0.0
        return {
            "root": root,
            "project": str(Path(project).resolve()),
            "mode": mode,
            "build_cost_tokens": build_cost,
            "files_indexed": files_indexed,
            "overview_tokens": overview_tokens,
            "source_tokens": source_tokens,
            "module_tokens": module_tokens,
            "largest_module": largest_module,
            "overview_source_ratio": ratio,
        }
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


def process_runs_file(runs_file: str | None) -> dict:
    """Read and aggregate --runs-file, returning per-condition stats."""
    if not runs_file:
        return {"conditions": {}, "discarded": 0}

    with open(runs_file) as f:
        data = json.load(f)

    runs = data.get("runs", [])
    kept = [r for r in runs if r.get("diff_nonempty", True)]
    discarded = len(runs) - len(kept)

    # Group by (condition, task)
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in kept:
        key = (r.get("condition", "unknown"), r.get("task", "unknown"))
        groups.setdefault(key, []).append(r)

    conditions = {}
    for (condition, task), group in sorted(groups.items()):
        n = len(group)
        mean_input = sum(r.get("input_tokens", 0) for r in group) / n
        mean_cost = sum(r.get("cost_usd", 0) for r in group) / n
        mean_files = sum(r.get("files_read", 0) for r in group) / n
        mean_calls = sum(r.get("tool_calls", 0) for r in group) / n
        conditions[(condition, task)] = {
            "n": n,
            "mean_input_tokens": mean_input,
            "mean_cost_usd": mean_cost,
            "mean_files_read": mean_files,
            "mean_tool_calls": mean_calls,
        }

    return {"conditions": conditions, "discarded": discarded}


def compute_break_even(build_cost_tokens: int,
                       conditions: dict) -> str | None:
    """Return break-even in sessions, or None if not computable."""
    baseline = None
    with_tool = None
    for (condition, _), stats in conditions.items():
        if condition == "baseline":
            baseline = stats["mean_input_tokens"]
        elif condition == "with_tool":
            with_tool = stats["mean_input_tokens"]

    if baseline is None or with_tool is None:
        return None

    diff = baseline - with_tool
    if diff <= 0:
        return None

    return build_cost_tokens / diff


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure agentmem build cost and payback break-even.")
    parser.add_argument("--project", default="benchmark/sample_project",
                        help="Project directory to build memory for "
                             "(default: benchmark/sample_project)")
    parser.add_argument("--keep", action="store_true",
                        help="Do not delete the temp directory after running")
    parser.add_argument("--runs-file", default=None,
                        help="JSON file of measured agent runs")
    args = parser.parse_args(argv)

    if not os.path.isdir(args.project):
        print(f"Error: project directory not found: {args.project}",
              file=sys.stderr)
        return 1

    build = build_memory(args.project)

    if build["mode"] == "fallback":
        print("WARNING: Fallback mode: results are not representative.",
              file=sys.stderr)

    runs = process_runs_file(args.runs_file)

    build_usd = build["build_cost_tokens"] / 1e6 * GEMINI_PRICE_PER_MILLION_TOKENS

    print("=== Agentmem Benchmark ===")
    print(f"Project: {build['project']}")
    print(f"Mode: {build['mode']}")
    print(f"Files indexed: {build['files_indexed']}")
    print(f"Build cost (one-time): {build['build_cost_tokens']:,} tokens "
          f"(≈ ${build_usd:.2f} at Gemini "
          f"${GEMINI_PRICE_PER_MILLION_TOKENS}/1M tokens)")
    print(f"Overview tokens (per session): {build['overview_tokens']:,}")
    print()

    print("Static comparison (reading source vs one MCP read):")
    print(f"  Tokens in all source files:    {build['source_tokens']:,}")
    ratio = build["overview_source_ratio"]
    print(f"  One get_overview call:         {build['overview_tokens']:,} "
          f"tokens (overview/source: {ratio:.1%})")
    print(f"  One get_module call for "
          f"{build['largest_module']}: {build['module_tokens']:,} tokens")
    print()

    if args.runs_file:
        print(f"Runs file: {args.runs_file}")
        print(f"Runs discarded (diff_nonempty=false): {runs['discarded']}")
        print()
        print(f"{'Condition':<16} {'Task':<20} {'N':>4} "
              f"{'Mean Input Tokens':>18} {'Mean Cost ($)':>14} "
              f"{'Mean Files Read':>14} {'Mean Tool Calls':>14}")
        print("-" * 100)
        for (condition, task), stats in runs["conditions"].items():
            print(f"{condition:<16} {task:<20} {stats['n']:>4} "
                  f"{stats['mean_input_tokens']:>18,.1f} "
                  f"{stats['mean_cost_usd']:>14,.4f} "
                  f"{stats['mean_files_read']:>14,.1f} "
                  f"{stats['mean_tool_calls']:>14,.1f}")
        print()

        by_task = {}
        for (condition, task), s in runs["conditions"].items():
            by_task.setdefault(task, {})[condition] = s

        print("Per-task payback:")
        for task, c in sorted(by_task.items()):
            if "baseline" not in c or "with_tool" not in c:
                print(f"  {task}: needs both baseline and with_tool runs")
                continue
            tok = c["baseline"]["mean_input_tokens"] - c["with_tool"]["mean_input_tokens"]
            usd = c["baseline"]["mean_cost_usd"] - c["with_tool"]["mean_cost_usd"]
            if tok <= 0 or usd <= 0:
                print(f"  {task}: no payback (saves {tok:,.0f} tokens, ${usd:.2f} per session)")
            else:
                print(f"  {task}: saves {tok:,.0f} tokens, ${usd:.2f} per session; "
                      f"build cost ${build_usd:.3f} repaid in {build_usd / usd:.2f} sessions")
    else:
        print("No --runs-file provided; skipping per-condition analysis "
              "and break-even calculation.")

    if not args.keep:
        shutil.rmtree(build["root"], ignore_errors=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())

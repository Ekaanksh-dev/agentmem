"""Format benchmark results as a Markdown report."""

import json
import os
import sys


def report(data: dict, output_path: str = "benchmark/results/REPORT.md") -> str:
    """Render *data* as Markdown and write to *output_path*."""

    lines = [
        "# Agentmem Benchmark Report",
        "",
        f"Project: {data.get('project', 'N/A')}",
        f"Mode: {data.get('mode', 'N/A')}",
        f"Files indexed: {data.get('files_indexed', 0)}",
        f"Build cost (one-time): {data.get('build_cost_tokens', 0):,} tokens",
        f"Overview tokens (per session): {data.get('overview_tokens', 0):,}",
        "",
    ]

    conditions = data.get("conditions", {})
    discarded = data.get("discarded", 0)

    if conditions:
        lines.append("## Runs discarded")
        lines.append(f"{discarded} run(s) discarded (diff_nonempty=false).")
        lines.append("")

        lines.append("## Per-condition results")
        lines.append("")
        lines.append(
            "| Condition | Task | N | Mean input tokens | Mean cost ($) |"
            " Mean files read | Mean tool calls |"
        )
        lines.append(
            "|-----------|------|---|-------------------|---------------|"
            "----------------|-----------------|"
        )
        for (condition, task), stats in conditions.items():
            lines.append(
                f"| {condition} | {task} | {stats['n']} |"
                f" {stats['mean_input_tokens']:,.1f} |"
                f" {stats['mean_cost_usd']:,.4f} |"
                f" {stats['mean_files_read']:,.1f} |"
                f" {stats['mean_tool_calls']:,.1f} |"
            )
        lines.append("")

        be = data.get("break_even_sessions")
        lines.append("## Break-even")
        if be is None:
            lines.append(
                "No per-session saving measured; memory does not pay back "
                "on this project/task."
            )
        else:
            lines.append(f"{be:.1f} sessions.")
        lines.append("")
    else:
        lines.append("## Per-condition results")
        lines.append("")
        lines.append("No --runs-file provided; skipping analysis.")
        lines.append("")

    lines.append("## Limitations")
    lines.append("")
    lines.append("- Small sample size (n may be 1 per condition).")
    lines.append("- Results are for a single model/configuration only.")
    lines.append("- Savings appear on large projects and vague tasks; on small,")
    lines.append("  well-named projects, tool-call overhead can cost more than")
    lines.append("  the file reads it saves.")
    lines.append("- Token counts are estimates unless real API usage metadata")
    lines.append("  was available during the build.")

    md = "\n".join(lines) + "\n"

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w") as f:
        f.write(md)

    return md


if __name__ == "__main__":
    # Accept: python benchmark/report.py <json_path> [output_md_path]
    json_path = sys.argv[1] if len(sys.argv) > 1 else None
    output_path = sys.argv[2] if len(sys.argv) > 2 \
        else "benchmark/results/REPORT.md"

    if json_path is None:
        print("Usage: python benchmark/report.py <benchmark.json> "
              "[output.md]", file=sys.stderr)
        sys.exit(1)

    with open(json_path) as f:
        data = json.load(f)
    print(report(data, output_path))

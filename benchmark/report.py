"""Format benchmark results as a human-readable report."""

import json
import sys


def report(path: str) -> str:
    with open(path) as f:
        data = json.load(f)

    lines = [
        "Agentmem Benchmark Report",
        "=" * 40,
        f"Sample project: {data['sample_project']}",
        f"Files indexed:  {data['files_indexed']}",
        "",
        "Token usage (estimated, ~4 chars/token):",
        f"  Naive full read of all files:   {data['naive_tokens_full_read']:,} tokens",
        f"  Agentmem summarization spent:   {data['agentmem_tokens_spent']:,} tokens",
        f"  Tokens saved:                   {data['tokens_saved']:,} tokens",
        f"  Savings:                        {data['savings_percent']}%",
        "",
        f"File read calls (agentmem tools): {data['file_read_calls']}",
        "",
        "Refresh output:",
        f"  {data['refresh_output']}",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "benchmark/results/result.json"
    print(report(path))

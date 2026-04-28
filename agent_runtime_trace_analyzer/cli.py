"""Small CLI utilities for trace files."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect Agent Runtime Trace Analyzer JSONL files.")
    parser.add_argument("trace_file", type=Path)
    args = parser.parse_args()

    event_counts: Counter[str] = Counter()
    decisions: Counter[str] = Counter()
    max_score = 0

    with args.trace_file.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            event = json.loads(line)
            event_type = event.get("event_type", "<unknown>")
            event_counts[event_type] += 1
            if event_type == "decision":
                decision = event.get("payload", {}).get("decision", {})
                decisions[decision.get("action", "<unknown>")] += 1
                max_score = max(max_score, int(decision.get("score", 0)))

    print(f"events: {sum(event_counts.values())}")
    print("event_types:")
    for name, count in event_counts.most_common():
        print(f"  {name}: {count}")
    if decisions:
        print("decisions:")
        for action, count in decisions.most_common():
            print(f"  {action}: {count}")
        print(f"max_score: {max_score}")


if __name__ == "__main__":
    main()

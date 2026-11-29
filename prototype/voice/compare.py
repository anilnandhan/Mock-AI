"""Summarise prototype sessions per speech-to-text provider.

    uv run compare.py              # every session in logs/
    uv run compare.py --last       # only the latest session of each provider

For each provider: how many turns, how fast Ren answered after you stopped
talking (median and slowest 10%), how often Ren was interrupted, and the
transcripts of what you said, so you can check them against what you meant.
"""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

LOGS = Path(__file__).resolve().parent / "logs"


def load(only_last: bool) -> dict[str, list[dict]]:
    files = sorted(LOGS.glob("*.jsonl"))
    if only_last:
        latest: dict[str, Path] = {}
        for f in files:
            latest[f.name.split("-")[0]] = f
        files = list(latest.values())
    rows: dict[str, list[dict]] = defaultdict(list)
    for f in files:
        for line in f.read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                row["session"] = f.stem
                rows[row["provider"]].append(row)
    return rows


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(p * (len(ordered) - 1))))]


def main():
    rows = load("--last" in sys.argv)
    if not rows:
        print(f"No sessions yet in {LOGS}. Run the bot and talk to Ren first.")
        return

    print(f"{'provider':<12} {'sessions':>8} {'your turns':>10} {'median wait':>12} {'slowest 10%':>12} {'Ren cut off':>12}")
    for provider, items in sorted(rows.items()):
        waits = [r["seconds"] for r in items if r["kind"] == "latency"]
        users = [r for r in items if r["kind"] == "user"]
        rens = [r for r in items if r["kind"] == "ren"]
        cut = sum(1 for r in rens if r.get("interrupted"))
        sessions = len({r["session"] for r in items})
        med = f"{statistics.median(waits):.2f}s" if waits else "-"
        p90 = f"{pct(waits, 0.9):.2f}s" if waits else "-"
        print(f"{provider:<12} {sessions:>8} {len(users):>10} {med:>12} {p90:>12} {cut:>5} of {len(rens):<4}")

    for provider, items in sorted(rows.items()):
        print(f"\n=== What {provider} heard you say ===")
        for r in items:
            if r["kind"] == "user":
                print(f"  [{r['session'][-6:]} {r['t']:>6.1f}s] {r['text']}")


if __name__ == "__main__":
    main()

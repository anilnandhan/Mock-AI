"""Run scenarios several times and report rates, not single pass/fail results.

One run of a scenario is noisy: the same prompt passes one run and fails the next. So a
change counts only if a rate moves across several runs.

    uv run python -m sim.batch all --repeat 3              # every scenario, 3 runs each, in parallel
    uv run python -m sim.batch typical stuck --repeat 2 --jobs 4
    uv run python -m sim.batch --from sim/runs/1209-01*    # rates over runs already saved (free)

Each run is its own process (the simulator's fake clock is global, so runs can't share one).
The summary is printed and saved as sim/runs/<time>-summary.md and .json.
"""

import argparse
import asyncio
import json
import re
import statistics as st
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .checks import COMPOUND, NOTES_MENTION
from .scenarios import SCENARIOS

RUNS = Path(__file__).parent / "runs"
DONE_MARKERS = ("[ok]",)


def run_metrics(out: Path) -> dict:
    """The numbers that describe one saved run."""
    turns = json.loads((out / "turns.json").read_text())
    report = json.loads((out / "report.json").read_text()) if (out / "report.json").exists() else None
    checks = json.loads((out / "checks.json").read_text()) if (out / "checks.json").exists() else []
    judge = json.loads((out / "judge.json").read_text()) if (out / "judge.json").exists() else None
    cost = json.loads((out / "cost.json").read_text()) if (out / "cost.json").exists() else {"items": []}

    ren = [t for t in turns if t["who"] == "ren" and t.get("source") == "llm"]
    spoken = [t for t in ren if t.get("marker") in DONE_MARKERS or (t.get("marker") is None and t["text"])]
    questions = [t for t in spoken if "?" in t["text"] and t.get("phase") != "debrief"]
    first = sorted(t["first_word_s"] for t in spoken if t.get("first_word_s"))
    return {
        "scenario": out.name.split("-", 2)[-1],
        "dir": out.name,
        "verdict": report and report.get("verdict"),
        "replies": len(ren),
        "no_marker": sum(1 for t in ren if t.get("marker") is None),
        "notes_mentioned": sum(1 for t in spoken if NOTES_MENTION.search(t["text"])),
        "questions": len(questions),
        "compound": sum(1 for t in questions if COMPOUND.search(t["text"])),
        "first_word_median": st.median(first) if first else None,
        "first_word_p90": first[max(0, int(len(first) * 0.9) - 1)] if first else None,
        "checks": {c["check"]: c["pass"] for c in checks},
        "judge": {a["question"]: a["pass"] for a in (judge or {}).get("answers", [])},
        "judge_notes": len((judge or {}).get("other_problems", [])),
        "app_usd": sum(i["cost_usd"] for i in cost["items"] if not i["source"].startswith("sim_")),
        "sim_usd": sum(i["cost_usd"] for i in cost["items"] if i["source"].startswith("sim_")),
    }


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}%" if d else "-"


def _spread(values: list[float], fmt: str = "{:.0f}") -> str:
    values = [v for v in values if v is not None]
    if not values:
        return "-"
    if len(values) == 1:
        return fmt.format(values[0])
    return f"{fmt.format(st.mean(values))} ({fmt.format(min(values))}-{fmt.format(max(values))})"


def summarise(runs: list[dict]) -> str:
    """A markdown summary: one table of rates per scenario, then every check and judge question with its pass rate."""
    by = defaultdict(list)
    for r in runs:
        by[r["scenario"]].append(r)
    lines = [
        f"# Simulator rates: {len(runs)} runs",
        "",
        "Rates over all runs of each scenario; a number in brackets is the range across runs.",
        "",
        "| Scenario | Runs | Verdicts | Compound questions | No marker | Notes mentioned | First word median / p90 (s) | Judge passed | App $ |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, rs in by.items():
        verdicts = ", ".join(sorted({str(r["verdict"]) for r in rs}))
        compound = _pct(sum(r["compound"] for r in rs), sum(r["questions"] for r in rs))
        compound += " (" + "/".join(_pct(r["compound"], r["questions"]) for r in rs) + ")"
        judged = [p for r in rs for p in r["judge"].values()]
        lines.append(
            f"| {name} | {len(rs)} | {verdicts} | {compound} | {_spread([r['no_marker'] for r in rs])} | "
            f"{sum(r['notes_mentioned'] for r in rs)} in {sum(1 for r in rs if r['notes_mentioned'])}/{len(rs)} runs | "
            f"{_spread([r['first_word_median'] for r in rs], '{:.1f}')} / {_spread([r['first_word_p90'] for r in rs], '{:.1f}')} | "
            f"{_pct(sum(judged), len(judged))} | {_spread([r['app_usd'] for r in rs], '{:.2f}')} |"
        )
    lines += ["", "## Pass rate of each check and judge question", ""]
    for name, rs in by.items():
        lines.append(f"### {name}")
        rates = defaultdict(list)
        for r in rs:
            for q, ok in {**r["checks"], **{f"(judge) {k}": v for k, v in r["judge"].items()}}.items():
                rates[q].append(ok)
        for q, oks in rates.items():
            flag = "" if all(oks) else "  <--"
            lines.append(f"- {sum(oks)}/{len(oks)}  {q[:140]}{flag}")
        lines.append("")
    total = sum(r["app_usd"] + r["sim_usd"] for r in runs)
    lines.append(f"Total spent on these runs: ${total:.2f}")
    return "\n".join(lines)


async def _run(name: str, sem: asyncio.Semaphore, judge: bool) -> Path | None:
    async with sem:
        args = [sys.executable, "-m", "sim.run", name] + ([] if judge else ["--no-judge"])
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await proc.communicate()
        text = out.decode(errors="replace")
        found = re.search(r"saved to (\S+)", text)
        if not found:
            print(f"  {name}: no run folder (exit {proc.returncode})\n{text[-1500:]}")
            return None
        print(f"  {name}: done -> {Path(found.group(1)).name}", flush=True)
        return Path(found.group(1))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", help=f"one or more of: {', '.join(SCENARIOS)}, or all")
    parser.add_argument("--repeat", type=int, default=3, help="runs per scenario (default 3)")
    parser.add_argument("--jobs", type=int, default=7, help="runs at the same time (default 7)")
    parser.add_argument("--no-judge", action="store_true", help="skip the model judge")
    parser.add_argument("--from", dest="existing", nargs="+", help="summarise saved run folders instead of running")
    args = parser.parse_args()

    if args.existing:
        dirs = [Path(d) for d in args.existing if Path(d).is_dir() and (Path(d) / "turns.json").exists()]
    else:
        names = list(SCENARIOS) if args.scenarios == ["all"] else args.scenarios
        unknown = [n for n in names if n not in SCENARIOS]
        if not names or unknown:
            sys.exit(f"unknown or no scenario(s): {', '.join(unknown)}")
        sem = asyncio.Semaphore(args.jobs)
        jobs = [n for _ in range(args.repeat) for n in names]
        print(f"running {len(jobs)} simulations, {args.jobs} at a time")
        dirs = [d for d in await asyncio.gather(*(_run(n, sem, not args.no_judge) for n in jobs)) if d]

    runs = [run_metrics(d) for d in sorted(dirs)]
    summary = summarise(runs)
    print("\n" + summary)
    stamp = datetime.now().strftime("%m%d-%H%M%S")
    (RUNS / f"{stamp}-summary.md").write_text(summary + "\n")
    (RUNS / f"{stamp}-summary.json").write_text(json.dumps(runs, indent=1))
    print(f"\nsaved to {RUNS / f'{stamp}-summary.md'}")


if __name__ == "__main__":
    asyncio.run(main())

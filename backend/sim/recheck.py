"""Run the automatic checks again on saved runs, for free (no model calls).

After changing sim/checks.py, recheck old runs instead of paying for new ones:

    uv run python -m sim.recheck sim/runs/1208-175931-strong     # one or more run folders
    uv run python -m sim.recheck all                              # every saved run

The scenario comes from the folder name; checks.json is rewritten.
"""

import json
import sys
from pathlib import Path

from .checks import run_checks
from .scenarios import SCENARIOS

RUNS = Path(__file__).parent / "runs"


def recheck(out: Path) -> None:
    name = out.name.split("-", 2)[-1]
    scenario = SCENARIOS.get(name)
    if scenario is None or not (out / "turns.json").exists():
        print(f"skip {out.name}: no scenario '{name}' or no turns.json")
        return
    turns = json.loads((out / "turns.json").read_text())
    report = json.loads((out / "report.json").read_text()) if (out / "report.json").exists() else None
    feedback = report is not None or any(t.get("phase") == "debrief" for t in turns)  # was it switched on
    checks = run_checks(turns, report, scenario, feedback=feedback)
    (out / "checks.json").write_text(json.dumps(checks, indent=1))
    print(f"\n--- {out.name}")
    for c in checks:
        print(f"  {'PASS' if c['pass'] else 'FAIL'}  {c['check']}" + (f"  -- {c['detail'][:200]}" if not c["pass"] and c["detail"] else ""))


def main() -> None:
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    dirs = sorted(p for p in RUNS.iterdir() if p.is_dir()) if args == ["all"] else [Path(a) for a in args]
    for d in dirs:
        recheck(d)


if __name__ == "__main__":
    main()

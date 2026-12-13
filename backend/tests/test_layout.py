"""The code's boundaries: only app/call/ may use Pipecat.

The interview logic, the report and the API must not depend on the voice pipeline, so
the simulator and the tests can run them directly, and the voice side can change
(another speech-to-text or voice) without touching them.
"""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
VOICE_ONLY = ("pipecat",)
ALLOWED = {"call"}  # app/call/ is the only package that may import Pipecat


def _imports(path: Path) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return names


def test_only_the_call_package_imports_pipecat():
    offenders = []
    for path in APP.rglob("*.py"):
        if path.relative_to(APP).parts[0] in ALLOWED:
            continue
        if any(name.split(".")[0] in VOICE_ONLY for name in _imports(path)):
            offenders.append(str(path.relative_to(APP)))
    assert not offenders, f"Pipecat imported outside app/call/: {offenders}"


def test_interview_and_report_do_not_import_the_call():
    offenders = []
    for package in ("interview", "report"):
        for path in (APP / package).rglob("*.py"):
            source = path.read_text()
            if "from ..call" in source or "from app.call" in source:
                offenders.append(str(path.relative_to(APP)))
    assert not offenders, f"interview/report depend on the live call: {offenders}"

"""The one clock the interview runs on.

Everything that measures interview time (elapsed time, silences, check-ins, the debrief's
length) reads it through this module, so the simulator can replace it in one place with a
fake clock that jumps over silences and typing.

Call these as clock.monotonic() and clock.utcnow() (not `from .clock import ...`), so a
replaced clock is seen everywhere.
"""

import time
from datetime import datetime, timezone


def monotonic() -> float:
    return time.monotonic()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)

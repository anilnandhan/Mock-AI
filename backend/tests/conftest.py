import pytest


@pytest.fixture(autouse=True)
def _no_real_report_check(monkeypatch):
    """The report's fact check calls the real API; tests never should (they test it with a fake)."""
    from app.config import settings

    monkeypatch.setattr(settings, "report_check_model", "")
    # Feedback is off for the beta; the tests cover it as it works when turned on.
    monkeypatch.setattr(settings, "feedback_enabled", True)

import logging

import pytest


SENTINEL = "SENTINEL-CANDIDATE-TEXT"


@pytest.fixture
def error_logs(client, monkeypatch, caplog):
    # Enable capture after the database harness has configured logging.
    for logger in logging.Logger.manager.loggerDict.values():
        if isinstance(logger, logging.Logger):
            monkeypatch.setattr(logger, "disabled", False)
    caplog.set_level(logging.INFO)
    caplog.clear()

    def check(expected=None, exception_class=None, *, frames=False):
        if expected is not None:
            matched = [record for record in caplog.records if expected in record.getMessage()]
            assert matched
            if exception_class:
                assert all(exception_class in record.getMessage() for record in matched)
            if frames:
                assert all(" in " in (record.exc_text or "") for record in matched)
        for record in caplog.records:
            assert SENTINEL not in record.getMessage()
            assert SENTINEL not in repr(record.args)
            assert SENTINEL not in (record.exc_text or "")
            assert SENTINEL not in logging.Formatter().format(record)
            assert record.exc_info is None

    return check

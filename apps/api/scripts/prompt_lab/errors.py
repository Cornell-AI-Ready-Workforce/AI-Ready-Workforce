import re

# App error namespaces used by arm execution. LabError carries lab-owned codes.
APP_CODE_PREFIXES = ("provider_", "scoring_", "export_", "instrument_", "rubric_")


def safe_error_code(error):
    if isinstance(error, LabError):
        return error.code
    value = getattr(error, "code", None)
    if value is None and len(error.args) == 1:
        value = error.args[0]
    if (
        isinstance(value, str)
        and value.startswith(APP_CODE_PREFIXES)
        and re.fullmatch(r"[a-z][a-z0-9]*_[a-z0-9_]+(?::[a-z0-9_.-]+)*", value)
    ):
        return value
    return type(error).__name__


class LabError(RuntimeError):
    """A safe error code, with an optional text-free diagnostic."""

    def __init__(self, code, *, status="harness_error", detail=None):
        super().__init__(code)
        self.code, self.status, self.detail = code, status, detail

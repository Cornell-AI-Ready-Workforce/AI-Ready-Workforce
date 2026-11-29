"""The A/B harness refuses an export or packet it cannot trust with this error."""


class ExportValidationError(ValueError):
    pass

"""Lab error classes with no third-party imports, so the engine closure stays polars-free."""


class RescoreError(ValueError):
    """A diagnostic code that contains no participant text."""

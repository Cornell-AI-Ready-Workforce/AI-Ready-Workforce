from collections.abc import Iterable
from typing import Any

from sqlalchemy import ARRAY, String, any_, literal


def any_id(ids: Iterable[str]) -> Any:
    # One array parameter keeps large runs under PostgreSQL's 65,535 parameter limit.
    return any_(literal(list(ids), ARRAY(String)))

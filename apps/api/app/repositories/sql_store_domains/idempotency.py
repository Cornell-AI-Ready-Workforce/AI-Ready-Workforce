from __future__ import annotations

from copy import deepcopy
from typing import Any

from sqlalchemy import delete
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import sessionmaker

from app.models.jobs import (
    IdempotencyCacheModel,
)
from app.repositories.sql_store_domains.values import _now


class SQLIdempotencyCache:
    def __init__(self, *, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    def get(self, scope: str, key: str) -> dict[str, Any] | None:
        with self._session_factory() as db:
            row = db.get(IdempotencyCacheModel, {"scope": scope, "key": key})
            if row is None:
                return None
            return deepcopy(row.payload)

    def put(self, scope: str, key: str, payload: dict[str, Any]) -> None:
        with self._session_factory() as db:
            insert = sqlite.insert if db.get_bind().dialect.name == "sqlite" else postgresql.insert
            statement = insert(IdempotencyCacheModel).values(
                scope=scope, key=key, payload=deepcopy(payload), created_at=_now(),
            )
            db.execute(statement.on_conflict_do_update(
                index_elements=[IdempotencyCacheModel.scope, IdempotencyCacheModel.key],
                set_={"payload": statement.excluded.payload, "created_at": statement.excluded.created_at},
            ))
            db.commit()

    def clear(self) -> None:
        with self._session_factory() as db:
            db.execute(delete(IdempotencyCacheModel))
            db.commit()

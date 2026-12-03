from __future__ import annotations

from collections.abc import Iterable, Iterator
from copy import deepcopy
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.repositories.sql_store_domains.values import (
    _now,
    _to_db_value,
    _to_payload_value,
    _to_public_key,
    _to_storage_key,
)


class SQLRowMap:
    def __init__(
        self,
        *,
        session_factory: sessionmaker,
        model_cls: type[Base],
        key_attr: str = "id",
        uuid_keys: bool = True,
        tenant_parent: tuple[type[Base], str] | None = None,
    ) -> None:
        """Generic dict-like store backed by a single SQLAlchemy model.

        :param tenant_parent: optional ``(parent_model, link_column)``. When
            set, writes that don't include ``tenant_id`` in the payload look it
            up via ``SELECT parent.tenant_id FROM parent WHERE parent.id =
            child.<link_column>`` and stamp the result on the row. Used during
            Phase 1.2 expand to keep ``tenant_id`` populated without forcing
            every caller to pass it. The contract phase (1.4 NOT NULL +
            composite FKs) and 1.5 RLS together guarantee the column is
            always set on insert.
        """
        self._session_factory = session_factory
        self._model_cls = model_cls
        self._key_attr = key_attr
        self._uuid_keys = uuid_keys
        self._mapper = inspect(model_cls)
        self._tenant_parent_model = tenant_parent[0] if tenant_parent else None
        self._tenant_parent_link = tenant_parent[1] if tenant_parent else None
        self._has_tenant_id = "tenant_id" in self._mapper.columns

    def _serialize_row(self, row: Base) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for attr in self._mapper.column_attrs:
            column = attr.columns[0]
            payload_key = attr.key if column.name == "tenant_id" else column.name
            payload[payload_key] = _to_payload_value(getattr(row, attr.key))
        return payload

    def _values_for_write(self, key: Any, payload: dict[str, Any]) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for attr in self._mapper.column_attrs:
            column = attr.columns[0]
            column_name = column.name
            attr_name = attr.key

            if attr_name == self._key_attr:
                raw_value = _to_storage_key(key)
            elif column_name in payload:
                raw_value = payload[column_name]
            elif attr_name in payload:
                raw_value = payload[attr_name]
            elif column_name == "tenant_id" and "organization_id" in payload:
                # Schemas use serialization_alias="organization_id" — accept it.
                raw_value = payload["organization_id"]
            else:
                continue

            values[attr_name] = _to_db_value(column, raw_value)
        return values

    def _select_one(self, db, key: Any):
        model_key_attr = getattr(self._model_cls, self._key_attr)
        return db.execute(
            select(self._model_cls).where(model_key_attr == _to_storage_key(key))
        ).scalar_one_or_none()

    def get(self, key: Any, default: Any | None = None) -> dict[str, Any] | Any:
        with self._session_factory() as db:
            return self.get_in_session(db, key, default)

    def get_in_session(self, db, key, default=None, *, for_update=False, for_share=False):
        statement = select(self._model_cls).where(
            getattr(self._model_cls, self._key_attr) == _to_storage_key(key)
        )
        if for_update or for_share:
            statement = statement.with_for_update(read=for_share)
        row = db.execute(statement).scalar_one_or_none()
        return default if row is None else self._serialize_row(row)

    def __getitem__(self, key: Any) -> dict[str, Any]:
        row = self.get(key)
        if row is None:
            raise KeyError(key)
        return row

    def __setitem__(self, key: Any, payload: dict[str, Any]) -> None:
        with self._session_factory() as db:
            self.set_in_session(db, key, payload)
            db.commit()

    def set_in_session(self, db, key: Any, payload: dict[str, Any]) -> None:
        row = self._select_one(db, key)
        values = self._values_for_write(key, payload)
        self._maybe_resolve_tenant_id(db, key, values, existing_row=row)
        if row is None:
            db.add(self._model_cls(**values))
        else:
            for attr_name, value in values.items():
                setattr(row, attr_name, value)
        db.flush()

    def _maybe_resolve_tenant_id(
        self,
        db,
        key: Any,
        values: dict[str, Any],
        *,
        existing_row: Any,
    ) -> None:
        """Auto-populate ``tenant_id`` from the configured parent during 1.2 expand."""
        if not self._has_tenant_id or self._tenant_parent_model is None:
            return
        if values.get("tenant_id"):
            return
        if existing_row is not None and getattr(existing_row, "tenant_id", None):
            # Preserve a previously-resolved tenant rather than re-querying.
            return
        link_col = self._tenant_parent_link
        link_value = values.get(link_col)
        if link_value is None and link_col == self._key_attr:
            link_value = _to_storage_key(key)
        if link_value is None:
            return
        parent_pk = getattr(self._tenant_parent_model, "id")
        parent_tenant = getattr(self._tenant_parent_model, "tenant_id")
        resolved = db.execute(
            select(parent_tenant).where(parent_pk == link_value)
        ).scalar_one_or_none()
        if resolved is not None:
            values["tenant_id"] = resolved

    def values(self) -> list[dict[str, Any]]:
        with self._session_factory() as db:
            rows = db.execute(select(self._model_cls)).scalars().all()
            return [self._serialize_row(row) for row in rows]

    def values_where(self, *conditions: Any, **filters: str) -> list[dict[str, Any]]:
        if not conditions and not filters:
            raise ValueError("row_filters_required")
        statement = select(self._model_cls).where(
            *conditions,
            *(getattr(self._model_cls, key) == value for key, value in filters.items())
        )
        with self._session_factory() as db:
            rows = db.execute(statement).scalars().all()
            return [self._serialize_row(row) for row in rows]

    def get_many(self, keys: Iterable[Any]) -> list[dict[str, Any]]:
        keys = list(keys)
        if not keys:
            return []
        with self._session_factory() as db:
            return self.get_many_in_session(db, keys)

    def get_many_in_session(self, db, keys: Iterable[Any]) -> list[dict[str, Any]]:
        storage_keys = {_to_storage_key(key) for key in keys}
        if not storage_keys:
            return []
        column = getattr(self._model_cls, self._key_attr)
        rows = db.scalars(select(self._model_cls).where(column.in_(storage_keys)))
        return [self._serialize_row(row) for row in rows]

    def values_for_tenant(self, tenant_id: str, *, limit: int | None = None) -> list[dict[str, Any]]:
        if not self._has_tenant_id:
            return self.values()[:limit]
        tenant_column = getattr(self._model_cls, "tenant_id")
        statement = select(self._model_cls).where(tenant_column == tenant_id)
        if hasattr(self._model_cls, "updated_at"):
            statement = statement.order_by(getattr(self._model_cls, "updated_at").desc())
        if limit is not None:
            statement = statement.limit(limit)
        with self._session_factory() as db:
            rows = db.execute(statement).scalars().all()
            return [self._serialize_row(row) for row in rows]

    def items(self) -> list[tuple[Any, dict[str, Any]]]:
        with self._session_factory() as db:
            rows = db.execute(select(self._model_cls)).scalars().all()
            items: list[tuple[Any, dict[str, Any]]] = []
            for row in rows:
                key = _to_public_key(getattr(row, self._key_attr), uuid_keys=self._uuid_keys)
                items.append((key, self._serialize_row(row)))
            return items

    def __iter__(self) -> Iterator[Any]:
        key_attr = getattr(self._model_cls, self._key_attr)
        with self._session_factory() as db:
            keys = db.execute(select(key_attr)).scalars().all()
            for key in keys:
                yield _to_public_key(key, uuid_keys=self._uuid_keys)

    def clear(self) -> None:
        with self._session_factory() as db:
            db.execute(delete(self._model_cls))
            db.commit()


class SQLPayloadMap:
    def __init__(
        self,
        *,
        session_factory: sessionmaker,
        model_cls: type[Base],
        key_attr: str,
        payload_attr: str,
        uuid_keys: bool,
        tenant_parent: tuple[type[Base], str] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._model_cls = model_cls
        self._key_attr = key_attr
        self._payload_attr = payload_attr
        self._uuid_keys = uuid_keys
        self._tenant_parent_model = tenant_parent[0] if tenant_parent else None
        self._tenant_parent_link = tenant_parent[1] if tenant_parent else None
        self._has_tenant_id = (
            tenant_parent is not None
            and "tenant_id" in inspect(model_cls).columns
        )

    def _select_one(self, db, key: Any):
        model_key_attr = getattr(self._model_cls, self._key_attr)
        return db.execute(
            select(self._model_cls).where(model_key_attr == _to_storage_key(key))
        ).scalar_one_or_none()

    def get(self, key: Any, default: Any | None = None) -> dict[str, Any] | Any:
        with self._session_factory() as db:
            row = self._select_one(db, key)
            if row is None:
                return default
            return deepcopy(getattr(row, self._payload_attr))

    def __getitem__(self, key: Any) -> dict[str, Any]:
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __setitem__(self, key: Any, payload: dict[str, Any]) -> None:
        now = _now()
        with self._session_factory() as db:
            row = self._select_one(db, key)
            if row is None:
                fields = {
                    self._key_attr: _to_storage_key(key),
                    self._payload_attr: deepcopy(payload),
                }
                if hasattr(self._model_cls, "created_at"):
                    fields["created_at"] = now
                if hasattr(self._model_cls, "updated_at"):
                    fields["updated_at"] = now
                if self._has_tenant_id:
                    tenant_id = self._resolve_tenant_id(db, key, payload)
                    if tenant_id is not None:
                        fields["tenant_id"] = tenant_id
                db.add(self._model_cls(**fields))
            else:
                setattr(row, self._payload_attr, deepcopy(payload))
                if hasattr(row, "updated_at"):
                    row.updated_at = now
                if self._has_tenant_id and not getattr(row, "tenant_id", None):
                    tenant_id = self._resolve_tenant_id(db, key, payload)
                    if tenant_id is not None:
                        row.tenant_id = tenant_id
            db.commit()

    def _resolve_tenant_id(self, db, key: Any, payload: dict[str, Any]) -> str | None:
        if self._tenant_parent_model is None:
            return None
        link_col = self._tenant_parent_link
        link_value = payload.get(link_col)
        if link_value is None and link_col == self._key_attr:
            link_value = _to_storage_key(key)
        if link_value is None:
            return None
        parent_pk = getattr(self._tenant_parent_model, "id")
        parent_tenant = getattr(self._tenant_parent_model, "tenant_id")
        return db.execute(
            select(parent_tenant).where(parent_pk == link_value)
        ).scalar_one_or_none()

    def values(self) -> list[dict[str, Any]]:
        with self._session_factory() as db:
            rows = db.execute(select(self._model_cls)).scalars().all()
            return [deepcopy(getattr(row, self._payload_attr)) for row in rows]

    def items(self) -> list[tuple[Any, dict[str, Any]]]:
        with self._session_factory() as db:
            rows = db.execute(select(self._model_cls)).scalars().all()
            return [
                (
                    _to_public_key(getattr(row, self._key_attr), uuid_keys=self._uuid_keys),
                    deepcopy(getattr(row, self._payload_attr)),
                )
                for row in rows
            ]

    def __iter__(self) -> Iterator[Any]:
        key_attr = getattr(self._model_cls, self._key_attr)
        with self._session_factory() as db:
            keys = db.execute(select(key_attr)).scalars().all()
            for key in keys:
                yield _to_public_key(key, uuid_keys=self._uuid_keys)

    def clear(self) -> None:
        with self._session_factory() as db:
            db.execute(delete(self._model_cls))
            db.commit()

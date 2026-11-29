"""Contracts for the disposable-database Alembic baseline."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from app.db.base import Base
from app.models import entities as _entities  # noqa: F401  (force registration)


VERSIONS_DIR = Path(__file__).resolve().parents[1] / "alembic" / "versions"
BASELINE_FILENAME = "20260811_0001_baseline.py"
RETIRED_TABLES = {
    "dashboard_states",
    "session_notebooks",
    "session_python_history",
    "session_sql_history",
}
RETIRED_COLUMNS = {
    "release_gate_snapshots": {
        "missing_bands",
        "retry_improved",
        "score_order_ok",
    },
    "tenant_configs": {"enabled_features"},
    "tenant_public_profiles": {"public_features"},
}


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_baseline_to_head_is_one_connected_chain() -> None:
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory(str(VERSIONS_DIR.parent))
    assert scripts.get_bases() == ["20260811_0001"]
    assert len(scripts.get_heads()) == 1
    chain = list(scripts.walk_revisions())
    assert chain[-1].revision == "20260811_0001"
    for newer, older in zip(chain, chain[1:]):
        assert newer.down_revision == older.revision


def test_orm_metadata_omits_retired_squash_residue() -> None:
    assert RETIRED_TABLES.isdisjoint(Base.metadata.tables)
    for table_name, retired_columns in RETIRED_COLUMNS.items():
        columns = set(Base.metadata.tables[table_name].c.keys())
        assert retired_columns.isdisjoint(columns)


def test_baseline_revision_and_residue_contract() -> None:
    module = _load_module("_baseline_migration", VERSIONS_DIR / BASELINE_FILENAME)

    assert module.revision == "20260811_0001"
    assert module.down_revision is None
    assert RETIRED_TABLES.isdisjoint(module.TENANT_OWNED_TABLES)

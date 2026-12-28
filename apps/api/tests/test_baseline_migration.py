"""Contracts for the disposable-database Alembic baseline."""

from __future__ import annotations

from pathlib import Path



VERSIONS_DIR = Path(__file__).resolve().parents[1] / "alembic" / "versions"


def test_baseline_to_head_is_one_connected_chain() -> None:
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory(str(VERSIONS_DIR.parent))
    assert scripts.get_bases() == ["20260811_0001"]
    assert len(scripts.get_heads()) == 1
    chain = list(scripts.walk_revisions())
    assert chain[-1].revision == "20260811_0001"
    for newer, older in zip(chain, chain[1:]):
        assert newer.down_revision == older.revision



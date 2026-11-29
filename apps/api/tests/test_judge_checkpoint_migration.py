"""The additive checkpoint migration upgrades, downgrades, and matches its declared head."""

import os
import subprocess
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def test_checkpoint_migration_round_trip_and_head_check():
    from conftest import _ADMIN_URL
    admin = create_engine(_ADMIN_URL, isolation_level="AUTOCOMMIT")
    name = "aiw_test_b3_migration_" + uuid4().hex[:12]
    target = make_url(_ADMIN_URL).set(database=name).render_as_string(hide_password=False)
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "apps/api/alembic.ini"))
    config.set_main_option("script_location", str(root / "apps/api/alembic"))
    config.attributes["database_url_override"] = target
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
        command.upgrade(config, "20261110_0003_assignment_modes")
        command.upgrade(config, "20261111_0001_judge_checkpoints")
        command.downgrade(config, "20261110_0003_assignment_modes")
        engine = create_engine(target)
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT to_regclass('steps_judge_checkpoints')")) is None
            assert connection.scalar(text("SELECT count(*) FROM information_schema.columns WHERE table_name='score_runs' AND column_name='judge_checkpoint_provenance'")) == 0
        engine.dispose()
        command.upgrade(config, "head")
        result = subprocess.run(["uv", "run", "python", "apps/api/scripts/check_migration_head.py"],
            env={**os.environ, "AIW_DATABASE_URL": target, "AIW_DATABASE_OWNER_URL": target},
            cwd=root, text=True, capture_output=True)
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"migration-head: OK {heads[0]}" in result.stdout
    finally:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()

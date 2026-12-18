from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, make_url, text


@pytest.mark.tenancy
@pytest.mark.postgres
def test_tryout_migration_round_trip(postgres_admin_url):
    name = "tryout_migration_" + uuid4().hex[:12]
    admin = create_engine(postgres_admin_url, isolation_level="AUTOCOMMIT")
    url = make_url(postgres_admin_url).set(database=name)
    engine = create_engine(url)
    api = Path(__file__).resolve().parents[1]
    config = Config(str(api / "alembic.ini"))
    config.set_main_option("script_location", str(api / "alembic"))
    config.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    prior = "20261209_0003_dispatch_summary"
    try:
        with admin.connect() as db:
            db.execute(text(f'CREATE DATABASE "{name}"'))
        command.upgrade(config, prior)
        command.upgrade(config, "20261217_0001_tryout_keys")
        assert any(index["name"] == "uq_active_tryout_key" and index["unique"]
                   for index in inspect(engine).get_indexes("scenario_assignments"))
        command.downgrade(config, prior)
        assert "tryout_key" not in {c["name"] for c in inspect(engine).get_columns("scenario_assignments")}
    finally:
        engine.dispose()
        with admin.connect() as db:
            db.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        admin.dispose()


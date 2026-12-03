"""The serving census accepts the promotion revision and its additive successor."""

from alembic import command
import psycopg
import pytest

from rubric_backfill_fixtures import notices, plane
from tests.recovery_day_sql_scope import SYNTHETIC_ONE_SHOTS

__all__ = ["plane"]
FILE = "score-switch-census-read.sql"
ACCEPTED = ("20261115_0001_score_promotions", "20261113_0001_call_metrics", "20261202_0001_query_indexes")


@pytest.mark.parametrize("revision", ACCEPTED)
def test_score_switch_census_accepts_each_revision(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    lines = notices(capsys, plane, FILE, one_shots_dir=SYNTHETIC_ONE_SHOTS)
    assert len(lines) == 14
    assert "score-switch-census: sessions 0" in lines
    assert all(line.startswith("score-switch-census: ") and line.endswith(" 0") for line in lines)


def test_score_switch_census_refuses_judge_checkpoints(capsys, plane):
    command.upgrade(plane.cfg, "20261111_0001_judge_checkpoints")
    with pytest.raises(psycopg.Error, match="score_switch_census_head_mismatch"):
        notices(capsys, plane, FILE, one_shots_dir=SYNTHETIC_ONE_SHOTS)
    assert "NOTICE" not in capsys.readouterr().out

from __future__ import annotations

from sqlalchemy import text

from tests.library_org_read_fixtures import LibrarySeed

from tests.recovery_day_sql_scope import FAMILY, TENANT as TENANT
FILE = "recovery-day-open-pairs-read.sql"
PREFIX = "recovery-day-open-pairs-read: "
REVISION = "20261202_0001_query_indexes"
ACCEPTED = ("20261111_0001_judge_checkpoints", "20261115_0001_score_promotions", "20261113_0001_call_metrics", REVISION)
LABELS = (
    "scoring_config recovery_day_v1",
    "scoring_config recovery_day_v2",
    "scoring_config recovery_day_v3",
    "scoring_config other",
    "task1_sessions active",
    "task1_sessions submitted",
    "task1_sessions scored",
    "task1_sessions void",
    "task1_sessions other",
    "pairs_open_scored",
    "pairs_open_unscored",
    "pairs_at_risk",
    "pairs_at_risk_launchable",
    "pairs_at_risk_age under_1_day",
    "pairs_at_risk_age 1_to_7_days",
    "pairs_at_risk_age over_7_days",
    "task2_links_unlaunched",
    "task2_sessions_unscored",
    "scoring_binding recovery_day_v1",
    "scoring_binding recovery_day_v3",
    "scoring_binding other",
)


class RecoverySeed(LibrarySeed):
    def org(self, tenant: str) -> str:
        if self.conn.scalar(text("SELECT EXISTS (SELECT 1 FROM organizations WHERE id = :id)"), {"id": tenant}):
            return tenant
        return super().org(tenant)

    def family(self, tenant: str, rubric_id: str, attempt_rubric_ids=(), status="published") -> str:
        family_id = super().family(tenant, rubric_id, attempt_rubric_ids, status)
        self.conn.execute(text("UPDATE task_families SET id = :target WHERE id = :id"),
                          {"target": FAMILY, "id": family_id})
        return FAMILY


def expected(values: tuple[int, ...], *, binding: tuple[int, int, int] = (0, 0, 1)) -> list[str]:
    return [PREFIX + f"{label} {value}" for label, value in zip(LABELS, (*values, *binding), strict=True)]

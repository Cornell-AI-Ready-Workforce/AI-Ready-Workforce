"""Synthetic runs, participants and sessions for the library organization read."""
from __future__ import annotations

import json

from sqlalchemy import text
from sqlalchemy.engine import Connection

from tests.rubric_backfill_fixtures import Seed

ROW_VALUE = "library-read-seed"
EMAIL = "synthetic@example.invalid"


class LibrarySeed(Seed):
    def __init__(self, conn: Connection, tenant: str, *, library: bool = False) -> None:
        super().__init__(conn)
        self.tenant = self.org(tenant)
        conn.execute(text("UPDATE organizations SET is_scenario_library = :library WHERE id = :tenant"),
                     {"library": library, "tenant": tenant})
        self.rubric_id = self.rubric()
        self.family_id = self.family(tenant, self.rubric_id)
        self.run_id = self.run("closed")

    def run(self, status: str) -> str:
        run_id = self._id()
        self.conn.execute(text("""INSERT INTO assessment_runs (id, tenant_id, task_family_id, title, status,
            attempt_keys, policy, panel_study, created_at, updated_at) VALUES (:id, :tenant, :family, :value, :status,
            '[]'::json, '{}'::json, false, :now, :now)"""),
            {"id": run_id, "tenant": self.tenant, "family": self.family_id, "value": ROW_VALUE,
             "status": status, "now": self.now})
        return run_id

    def participant(self, status: str | None = "scored", *, attempt: int | None = 1, group: str | None = None,
                    source: str | None = None, preview: bool = False, session_preview: bool = False,
                    scored_at: bool = False) -> tuple[str, str | None]:
        participant_id = self._id()
        session_id = None
        if status is not None:
            session_id = self.session(self.tenant, self.family_id, self.rubric_id)
            self.conn.execute(text("""UPDATE sessions SET status = :status, is_preview = :preview,
                candidate_id = :value, final_response = :response, policy = CAST(:policy AS json) WHERE id = :id"""),
                {"id": session_id, "status": status, "preview": session_preview, "value": ROW_VALUE, "response": ROW_VALUE,
                 "policy": json.dumps({"attempt_index": attempt, "attempt_group_id": group,
                                       "source_session_id": source, "assessment_participant_id": participant_id})})
        self.conn.execute(text("""INSERT INTO assessment_participants (id, tenant_id, run_id, task_family_id,
            session_id, is_preview, participant_label, participant_email, launch_token_hash, launch_metadata,
            attempt_index, attempt_group_id, source_session_id, attempt_role, scored_at, created_at, updated_at)
            VALUES (:id, :tenant, :run, :family, :session, :preview, :value, :email, :hash, '{}'::json,
            :attempt, :group, :source, :role, :scored, :now, :now)"""),
            {"id": participant_id, "tenant": self.tenant, "run": self.run_id, "family": self.family_id,
             "session": session_id, "preview": preview, "value": ROW_VALUE, "email": EMAIL, "hash": self._id(),
             "attempt": attempt, "role": {None: "single", 1: "baseline_evidence", 2: "final_memo"}[attempt],
             "group": group, "source": source, "scored": self.now if scored_at else None,
             "now": self.now})
        return participant_id, session_id

    def score_record(self, session_id: str) -> None:
        self.score_run(self.tenant, session_id, self.rubric_id)
        run_id = self.conn.scalar(text("UPDATE score_runs SET status = 'completed' WHERE session_id = :session "
                                       "RETURNING id"), {"session": session_id})
        self.conn.execute(text("""INSERT INTO score_results (id, tenant_id, session_id, score_run_id,
            objective_metrics, dimension_scores, confidence, needs_human_review, scorer_version, rubric_version,
            task_family_version, model_id, trigger_codes, trigger_impacts, scored_at, llm_traces, dimension_evidence)
            VALUES (:id, :tenant, :session, :run, '{}'::json, '{}'::json, 1, false, 's1', '1.0', '1', 'synthetic',
            '[]'::json, '[]'::json, :now, '[]'::json, '{}'::json)"""),
            {"id": self._id(), "tenant": self.tenant, "session": session_id, "run": run_id, "now": self.now})

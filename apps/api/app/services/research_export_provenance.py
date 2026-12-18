"""Library provenance for frozen sessions, read once within the export tenant."""
from sqlalchemy import select
from app.models.assessments import ScenarioAssignmentModel, ScenarioCopyModel
from app.models.sessions import SessionModel


RESEARCH_EXPORT_SCHEMA_VERSION = "1.12"
RESEARCH_EXPORT_LAYOUT = "per_run_record_class_jsonl"
RESEARCH_EXPORT_README = """# AI-Ready Workforce research export

Schema 1.12. One zip per run. `manifest.json` lists each `records/*.jsonl` file with its row count and sha256, each session with its ids and event digest, and the exporter version. `schema/records.json` lists the columns and join keys of each record class. `schema/events.json` lists each event type with its producers, trust and scoring eligibility. Events are ordered by `stream_position` within a session. Content fields are null when retention purged them; the matching `*_sha256` or `*_hash` field stays. exporter.git_sha is null when the build sets no AIW_GIT_SHA. event_digest is sha256 over the session's events in stream_position order, each serialised as compact JSON (separators "," and ":", sorted keys, non-ASCII unescaped) of {stream_position, event_type, occurred_at, payload}, where occurred_at is Python isoformat in UTC with a +00:00 offset and fractional seconds only when non-zero, and the serialised events are concatenated with no separator.

`submit_source` records `participant`, `timebox`, `autorevoke`, or `run_close`; it is null before submission. Raw sessions and submissions carry it; derived participant_context carries it. Historical submissions default to `participant`, except authoritative submission events identify timeout or run-close freezes. Historical timeout events cannot identify an autorevoke caller.

`participant_context.paused_count` counts pauses. `paused_seconds_total` sums their duration in seconds. Submission ends an open pause. Hidden time and time to first action exclude pauses.

`feedback_instances.copy_version` and `reaction_responses.copy_version` identify the authored feedback copy version, independently of the deployment release tag. New receipts use the code-owned copy version, initially `v0.1.13`. Exports preserve each recorded value, including legacy release tags and `unversioned`; existing receipts are not backfilled.

`library_scenario_id`, `library_scenario_slug` and `library_version` identify assigned library content. A version is null when the frozen family version differs from the copy provenance. Unassigned families have all three fields null.

A `scores` or `reports` row of a retired scoring protocol (any stored protocol other than `steps_v1`), or an `employer_analysis` or `interpretations` row of a session without a served `steps_v1` score, keeps its ids and provenance, has null score fields and `score_status` `scoring_protocol_retired`; other rows have a null `score_status`. A retired raw `sessions.feedback_instance_content` entry keeps only `score_status` and `version` or `scoring_protocol`.
"""

LIBRARY_COLUMNS = {"library_scenario_id": "VARCHAR(36)", "library_scenario_slug": "VARCHAR(120)", "library_version": "INTEGER"}
FAMILY_VERSION_EXPORT_FIELDS = ("family_version", "family_activated_at")


def family_version_fields(session, *, provenance):
    family = (session.instrument_snapshot or {}).get('task_family', {})
    return {**{key: family.get(key) for key in FAMILY_VERSION_EXPORT_FIELDS}, **library_fields(session, provenance)}


def _copies(tenant_id):
    return (select(ScenarioCopyModel.task_family_id, ScenarioCopyModel.family_version,
        ScenarioCopyModel.source_version, ScenarioAssignmentModel.scenario_id, ScenarioAssignmentModel.scenario_slug)
        .join(ScenarioAssignmentModel, (ScenarioAssignmentModel.tenant_id == ScenarioCopyModel.tenant_id)
              & (ScenarioAssignmentModel.id == ScenarioCopyModel.assignment_id))
        .where(ScenarioCopyModel.tenant_id == tenant_id))


def load_provenance(db, tenant_id, sessions):
    family_ids = {row.task_family_id for row in sessions}
    if not family_ids:
        return {}
    copies = db.execute(_copies(tenant_id).where(ScenarioCopyModel.task_family_id.in_(family_ids)))
    return {row.task_family_id: row for row in copies}


def packet_sessions(db, tenant_id, session_ids):
    # Packets need at most two sessions. A run export reads the shared catalog separately.
    copies = _copies(tenant_id).subquery()
    rows = db.execute(select(SessionModel, copies)
        .outerjoin(copies, copies.c.task_family_id == SessionModel.task_family_id)
        .where(SessionModel.tenant_id == tenant_id, SessionModel.id.in_(session_ids))
        .order_by(SessionModel.id)).all()
    return [row[0] for row in rows], {row.task_family_id: row for row in rows if row.task_family_id is not None}


def library_fields(session, provenance):
    row = provenance.get(session.task_family_id)
    frozen = (session.instrument_snapshot or {}).get('task_family', {}).get('family_version')
    return {"library_scenario_id": row.scenario_id if row else None,
            "library_scenario_slug": row.scenario_slug if row else None,
            "library_version": row.source_version if row and frozen == row.family_version else None}

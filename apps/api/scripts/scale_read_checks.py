"""Replay participant reads for result parity and forced-RLS negatives (#406)."""
import json


def participant_read(statement, frames):
    if not statement.startswith("SELECT"):
        return None
    where = statement.partition("WHERE")[2]
    functions = {frame.name for frame in frames}
    if "_assessment_identities" in functions:
        return "participant_identity"
    if "_find_existing" in functions and ("launch_metadata" in where or "study_entry_participant_id" in where):
        return "study_entry"
    if "_task_two_launched" in functions:
        return "task_two"
    if "event_logs.event_type" not in where:
        return None
    for function, name in (
        ("append_batch", "unique_event"),
        ("has_preflight_acknowledgement", "preflight"),
        # The save path calls list_timebox_events under its lock; its own label wins.
        ("save_candidate_workspace_revision", "save_timebox"),
        ("list_timebox_events", "timebox"),
        ("first_served_feedback", "first_feedback"),
        ("_closed", "chat_closed"),
        ("_served_payload", "chat_served"),
        ("availability", "chat_opened"),
    ):
        if function in functions:
            return name
    return None


def check_read(engine, item):
    from sqlalchemy import text

    def visible(rows):
        return bool(rows) and rows != [(False,)]

    def result(conn, *, original=False):
        sql = item["sql"]
        if item["participant_read"] == "study_entry":
            # Stabilize tied timestamps in both replays; leave the application query unchanged.
            sql = sql.replace("assessment_participants.created_at DESC",
                              "assessment_participants.created_at DESC, assessment_participants.id DESC")
        if original and item["participant_read"] == "study_entry":
            sql = sql.replace("assessment_participants.study_entry_participant_id",
                              "CAST((assessment_participants.launch_metadata -> 'external_ref') ->> 'participant_id' AS VARCHAR)")
        return [tuple(row) for row in conn.exec_driver_sql(sql, item["parameters"]).all()]

    def comparable(rows):
        values = [json.dumps(row, sort_keys=True, default=str) for row in rows]
        return values if "ORDER BY" in item["sql"] else sorted(values)

    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            for key, value in item["settings"].items():
                conn.execute(text("SELECT set_config(:key, :value, true)"), {"key": key, "value": value})
            conn.execute(text("SET LOCAL statement_timeout = '30s'"))
            indexed = result(conn)
            # A sequential execution is an independent oracle for index expression,
            # partial-predicate, ordering, and row-selection mistakes.
            for setting in ("enable_indexscan", "enable_indexonlyscan", "enable_bitmapscan"):
                conn.execute(text(f"SET LOCAL {setting} = off"))
            sequential = result(conn, original=True)
            conn.execute(text("SELECT set_config('app.current_tenant_id', 'scale-1', true)"))
            conn.execute(text("SELECT set_config('app.actor_type', 'staff', true)"))
            conn.execute(text("SELECT set_config('app.assessment_launch_token_hash', '', true)"))
            denied = result(conn)
            return {
                "positive": visible(indexed),
                "response_equal": comparable(indexed) == comparable(sequential),
                "cross_tenant_denied": not visible(denied),
            }
        finally:
            transaction.rollback()

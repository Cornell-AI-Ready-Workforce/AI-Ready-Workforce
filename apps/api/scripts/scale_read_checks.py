"""Replay participant reads for result parity and forced-RLS negatives (#406)."""
import json
import traceback


def participant_read(statement, frames):
    if not statement.startswith("SELECT"):
        return None
    where = statement.partition("WHERE")[2]
    functions = {frame.name for frame in frames}
    if "_assessment_identities" in functions and "assessment_participants." in where:
        return "participant_identity"
    if "_find_existing" in functions and ("launch_metadata" in where or "study_entry_participant_id" in where):
        return "study_entry"
    if "_task_two_launched" in functions and "assessment_participants." in where:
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
        ("_lock_open", "chat_gate"),
        ("_closed", "chat_closed"),
        ("_served_payload", "chat_served"),
        ("availability", "chat_opened"),
        ("read_chat", "chat_opened"),
    ):
        if function in functions:
            return name
    return None


def capture_statement(captured, item):
    # Different participant operations can execute identical SQL with different event types.
    frames = [f for f in traceback.extract_stack() if "/apps/api/app/" in f.filename]
    read = participant_read(item["sql"], frames)
    key = (item["sql"], tuple(sorted(item["settings"].items())), read)
    prior = captured.get(key)
    if prior is not None:
        prior["executions"] += 1
        # EXPLAIN the highest-row sample, then the slowest on a tie.
        if (item["returned_rows"], item["elapsed_ms"]) <= (prior["returned_rows"], prior["elapsed_ms"]):
            return
    source = (frames[-1].filename.split("/apps/api/")[-1] + ":" + str(frames[-1].lineno)) if frames else "scripts"
    item["source"] = prior["source"] if prior else source
    item["participant_read"] = read
    item["executions"] = prior["executions"] if prior is not None else 1
    captured[key] = item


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

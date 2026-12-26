"""Replay captured statements with PostgreSQL custom and generic plans."""
from scripts.scale_plan_nodes import nodes


def table_work(conn):
    from sqlalchemy import text
    # Tables without indexes report NULL for idx_tup_fetch.
    return {row.relname: {metric: getattr(row, metric) or 0 for metric in ("seq_scan", "seq_tup_read", "idx_tup_fetch")}
            for row in conn.execute(text("SELECT relname, seq_scan, seq_tup_read, idx_tup_fetch "
                                         "FROM pg_stat_xact_user_tables"))}


def explain_statement(engine, item, *, generic=False):
    from sqlalchemy import text
    with engine.connect() as conn:
        transaction = conn.begin()
        prepared = False
        try:
            for key, value in item["settings"].items():
                conn.execute(text("SELECT set_config(:key, :value, true)"), {"key": key, "value": value})
            conn.execute(text("SET LOCAL statement_timeout = '30s'"))
            before = table_work(conn) if item["sql"].lstrip().upper().startswith(("WITH", "UPDATE", "DELETE")) else {}
            if generic:
                from psycopg import ClientCursor
                parameters, values = item["parameters"], []

                class Bindings(dict):
                    def __missing__(self, key):
                        values.append(parameters[key])
                        self[key] = f"${len(values)}"
                        return self[key]

                # Captured SQLAlchemy SQL uses pyformat. Substitute parameter
                # positions only; ClientCursor quotes the values in EXECUTE.
                if isinstance(parameters, dict):
                    sql = item["sql"] % Bindings()
                else:
                    values = list(parameters or ())
                    sql = item["sql"] % tuple(f"${i + 1}" for i in range(len(values)))
                conn.execute(text("SET LOCAL plan_cache_mode = force_generic_plan"))
                with ClientCursor(conn.connection.driver_connection) as cursor:
                    cursor.execute("PREPARE scale_gate_read AS " + sql)
                    prepared = True
                    arguments = "(" + ", ".join(["%s"] * len(values)) + ")" if values else ""
                    cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE scale_gate_read" + arguments,
                                   values or None)
                    plan = cursor.fetchone()[0][0]
            else:
                plan = conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + item["sql"],
                                           item["parameters"]).scalar_one()[0]
            if any(node["Node Type"] == "ModifyTable" for node in nodes(plan["Plan"])):
                # Transaction-local counters include AFTER-trigger reads absent from EXPLAIN nodes.
                plan["table_work"] = {}
                for table, metrics in table_work(conn).items():
                    delta = {metric: value - before.get(table, {}).get(metric, 0) for metric, value in metrics.items()}
                    if any(delta.values()):
                        plan["table_work"][table] = delta
            return plan
        finally:
            transaction.rollback()
            # psycopg's rollback sends DEALLOCATE ALL when it holds auto-prepared statements.
            if prepared and conn.exec_driver_sql(
                    "SELECT 1 FROM pg_prepared_statements WHERE name = 'scale_gate_read'").first():
                conn.exec_driver_sql("DEALLOCATE scale_gate_read")

"""SQLite has no arrays: run the application's ``= ANY (:ids)`` filters as a json_each membership test."""
import json

from sqlalchemy import event


def support_any_id(engine) -> None:
    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def rewrite(_conn, _cursor, statement, parameters, _context, _many):
        if "= ANY (?)" in statement:
            statement = statement.replace("= ANY (?)", "IN (SELECT value FROM json_each(?))")
            parameters = tuple(json.dumps(value) if isinstance(value, list) else value for value in parameters)
        return statement, parameters

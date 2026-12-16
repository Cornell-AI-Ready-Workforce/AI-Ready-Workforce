"""Count the source opens recorded for one browser session.

A source open is a workspace_artifact_opened event on a source file, which
scoring counts as source_artifact_open_count. Prints counts only: content and
tokens do not cross the process boundary.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from uuid import UUID

REPO_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO_ROOT / "apps/api"))

SOURCE_STATUSES = {"source", "read_only"}


def count(session_id):
    from scripts.generation_tooling import add_connection_arguments, client_from_args
    from scripts.seed_qa_session import load_local_runtime_env

    load_local_runtime_env()
    parser = argparse.ArgumentParser()
    add_connection_arguments(parser)
    client = client_from_args(parser.parse_args([]))
    events, cursor = [], 0
    while cursor is not None:
        page = client.get(
            f"/v1/sessions/{session_id}/events?event_type=workspace_artifact_opened&limit=500&cursor={cursor}",
            step="read the session's file opens",
        )
        events.extend(page["items"])
        cursor = page["next_cursor"]
    sources = [event for event in events if str(event["payload"].get("status") or "").lower() in SOURCE_STATUSES]
    return {"opens": len(events), "sourceOpens": len(sources)}


if __name__ == "__main__":
    print(json.dumps(count(str(UUID(sys.argv[1])))))

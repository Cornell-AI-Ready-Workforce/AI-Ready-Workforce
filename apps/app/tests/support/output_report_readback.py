"""Check the employer report of one browser-submitted session with output_html_v1 deliverables.

The browser passes one entry per Deliverables slot: the label, the id and title
of the linked file and the revision id its save returned, and a mark it typed.
Each slot's file must be one submitted output deliverable whose
`content_markdown` is the Markdown projection of that revision, with no HTML
view, and which carries the slot's mark and no other slot's. Prints booleans
and counts only: content and tokens do not cross the process boundary.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from uuid import UUID

REPO_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO_ROOT / "apps/api"))


class ReadbackFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise ReadbackFailure(message)


def verify(session_id, slots):
    from app.content.formats.output_html_v1 import markdown
    from scripts.generation_tooling import add_connection_arguments, client_from_args
    from scripts.seed_qa_session import load_local_runtime_env

    load_local_runtime_env()
    parser = argparse.ArgumentParser()
    add_connection_arguments(parser)
    client = client_from_args(parser.parse_args([]))
    detail = client.get(f"/v1/employer/reports/{session_id}", step="read the employer report")
    require(detail.get("session", {}).get("id") == session_id, "Employer report session linkage mismatch")
    outputs = [row for row in detail["deliverables"] if row["artifact_manifest"].get("content_mode") == "output_html_v1"]
    require(outputs, "The employer report has no output_html_v1 deliverable")
    rows = {str(row["id"]): row for row in outputs}
    results = []
    for slot in slots:
        row = rows.get(slot["artifactId"])
        if row is None:
            results.append({"label": slot["label"], "inReport": False})
            continue
        artifact = client.get(f"/v1/sessions/{session_id}/workspace/artifacts/{row['id']}",
                              step="read the submitted output revision")
        revision = artifact["latest_revision"]
        others = [other for other in outputs if other is not row]
        results.append({
            "label": slot["label"],
            "inReport": True,
            "submitted": row["status"] == "submitted" and row["raw_content_retained"] is True,
            "markdownOnly": row["content_html"] is None and row["deck_unrenderable"] is False,
            "title": row["artifact_manifest"].get("title") == slot["title"],
            "savedRevision": revision["revision_id"] == slot["revisionId"],
            "markdown": row["content_markdown"] == markdown(revision["content"]),
            "ownMark": slot["mark"] in row["content_markdown"],
            "markElsewhere": any(slot["mark"] in other["content_markdown"] for other in others),
        })
    return {"outputs": len(outputs), "slots": results}


if __name__ == "__main__":
    try:
        print(json.dumps(verify(str(UUID(sys.argv[1])), json.loads(sys.argv[2]))))
    except ReadbackFailure as error:
        print(f"Output report readback failed: {error}", file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        # Transport errors can include credentials or response bodies.
        print(f"Output report readback failed: {type(error).__name__}", file=sys.stderr)
        sys.exit(1)

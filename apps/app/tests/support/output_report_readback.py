"""Check the employer report of one browser-submitted session with output_html_v1 deliverables.

Each submitted output deliverable must carry, as `content_markdown`, the
Markdown projection of its stored revision (architecture/output-html-v1.md
§ Text projection), with no HTML view. Prints counts only: content and tokens
do not cross the process boundary.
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


def verify(session_id, marks):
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
    matches = 0
    for row in outputs:
        require(row["status"] == "submitted" and row["raw_content_retained"] is True,
                "An output deliverable is not submitted with its content")
        require(row["content_html"] is None and row["deck_unrenderable"] is False,
                "An output deliverable has an HTML view or is flagged unrenderable")
        artifact = client.get(f"/v1/sessions/{session_id}/workspace/artifacts/{row['id']}",
                              step="read the submitted output revision")
        expected = markdown(artifact["latest_revision"]["content"])
        require(row["content_markdown"] == expected, "An output deliverable's Markdown differs from its stored revision")
        matches += 1
    found = sum(1 for mark in marks if any(mark in row["content_markdown"] for row in outputs))
    return {"outputs": len(outputs), "markdownMatches": matches, "marksFound": found}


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

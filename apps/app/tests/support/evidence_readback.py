"""Check one browser-created session against persisted records and public ZIPs."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import sys
from uuid import UUID
from zipfile import ZipFile

REPO_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO_ROOT / "apps/api"))


class EvidenceFailure(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise EvidenceFailure(message)


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def prompt_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return "\n".join(prompt_text(item) for item in value.values())
    if isinstance(value, list):
        return "\n".join(prompt_text(item) for item in value)
    return ""


class HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.parts.append("\n")


def revision_text(revision):
    content = revision["content"]
    if revision.get("metadata", {}).get("content_mode") == "deck_html_v1":
        parser = HTMLText()
        parser.feed(content)
        return "".join(parser.parts)
    if isinstance(content, str):
        return content
    require(isinstance(content, dict) and isinstance(content.get("blocks"), list),
            "Submitted marker requires textual or document content")
    return "\n".join(block["text"] for block in content["blocks"] if isinstance(block.get("text"), str))


def is_deck(revision):
    """An output_html_v1 file in the deck profile, which its html start tag names."""
    content = revision["content"]
    return (revision.get("metadata", {}).get("content_mode") == "output_html_v1" and isinstance(content, str)
            and 'data-profile="deck"' in content.partition("<head")[0])


def archive_records(response, kind, run_id, tenant_id):
    require(response.status_code == 200, f"{kind} ZIP HTTP status {response.status_code}")
    require(response.headers.get("X-Export-Sha256") == hashlib.sha256(response.content).hexdigest(),
            f"{kind} ZIP response checksum mismatch")
    records = {}
    with ZipFile(io.BytesIO(response.content)) as archive:
        members = archive.namelist()
        require(len(set(members)) == len(members), f"{kind} ZIP has duplicate members")
        manifest = json.loads(archive.read("manifest.json"))
        require(manifest.get("export_schema_version") in {f"1.{n}" for n in range(13)}, f"{kind} ZIP schema is unsupported")
        require(manifest.get("export_kind") == kind and manifest.get("run_id") == run_id,
                f"{kind} ZIP scope mismatch")
        require(manifest.get("exporter", {}).get("app_version"), f"{kind} ZIP exporter version missing")
        require(set(manifest["files"]) == set(members) - {"manifest.json"},
                f"{kind} ZIP checksum inventory is incomplete")
        require({"README.md", "schema/events.json", "schema/records.json"} <= set(manifest["files"]),
                f"{kind} ZIP schema members missing")
        for name, metadata in manifest["files"].items():
            body = archive.read(name)
            require(hashlib.sha256(body).hexdigest() == metadata["sha256"], f"{kind} checksum mismatch: {name}")
            if name.startswith("records/"):
                rows = [json.loads(line) for line in body.splitlines()]
                require(len(rows) == metadata["row_count"], f"{kind} row count mismatch: {name}")
                records[name.removeprefix("records/").removesuffix(".jsonl")] = rows
        definitions = json.loads(archive.read("schema/records.json"))
        require(set(definitions) == set(records), f"{kind} record schema inventory mismatch")
        for name, rows in records.items():
            columns = set(definitions[name]["columns"])
            for row in rows:
                require(set(row) == columns, f"{kind} record columns differ from schema: {name}")
                require(set(definitions[name]["join_keys"]) <= set(row), f"{kind} join keys missing: {name}")
                require(row.get("tenant_id", tenant_id) == tenant_id, f"{kind} exported record tenant differs from authenticated principal")
        if kind == "raw":
            definitions = json.loads(archive.read("schema/events.json"))["events"]
            for event in records["events"]:
                require(event["event_type"] in definitions, "Raw event has no exported schema definition")
                require(event["producer"] in definitions[event["event_type"]]["allowed_producers"],
                        "Raw event producer violates exported event schema")
    return manifest, records


def verify_digests(raw_manifest, derived_manifest, events):
    # Independent implementation of README's UTC compact-JSON stream algorithm.
    digests = {}
    for session in raw_manifest["sessions"]:
        ordered = sorted((event for event in events if event["session_id"] == session["session_id"]),
                         key=lambda event: event["stream_position"])
        positions = [event["stream_position"] for event in ordered]
        require(positions == list(range(1, len(ordered) + 1)), "Exported event stream is not contiguous")
        digest = hashlib.sha256()
        for event in ordered:
            occurred_at = datetime.fromisoformat(event["occurred_at"])
            require(occurred_at.tzinfo is not None, "Exported event time has no timezone")
            digest.update(compact({"stream_position": event["stream_position"], "event_type": event["event_type"],
                                   "occurred_at": occurred_at.astimezone(timezone.utc).isoformat(),
                                   "payload": event["payload"]}))
        require(session["event_digest"] == digest.hexdigest(), "Raw event digest mismatch")
        digests[session["session_id"]] = digest.hexdigest()
    require({session["session_id"]: session["event_digest"] for session in derived_manifest["sessions"]} == digests,
            "Derived event digests do not match the independent raw-event digest")


def own_rows(records, name, session_id):
    return [row for row in records[name] if row.get("session_id") == session_id]


def persisted_jobs(principal_session, session_id):
    from sqlalchemy import select
    from app.core.principal_context import PrincipalContext, with_principal
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel

    tenant_id = principal_session["organization_id"]
    principal = PrincipalContext(tenant_id=tenant_id, user_id=principal_session["user_id"],
                                 actor_type="staff", roles=(principal_session["role"],))
    with with_principal(principal), get_session_for_tenant(tenant_id) as db:
        jobs = db.execute(select(JobRunModel).where(JobRunModel.tenant_id == tenant_id,
                                                   JobRunModel.target_id == session_id)).scalars().all()
        return [{"jobType": row.job_type, "status": row.status, "traceParent": row.trace_parent,
                 "id": row.id} for row in jobs]


def steps_packet(raw, session_id, score):
    """The parsed packet and final reads of a Task 1 session, rebuilt from the raw ZIP rows."""
    from steps_packet_readback import task1_entry_sha256, task1_packet

    record = score.get("session_record") or {}
    require(score.get("scoring_protocol") == "steps_v1" and record, "Served score has no steps_v1 record")
    participant, = own_rows(raw, "participants", session_id)
    # A Task 2 packet also needs the Task 1 feedback mask, which this reader lacks.
    require(participant["attempt_index"] in (None, 1), "Evidence readback rebuilds Task 1 packets only")
    text, packet, reads = task1_packet(raw, session_id, participant["id"], record)
    require(hashlib.sha256(text.encode()).hexdigest() == record["packet_sha256"],
            "Served steps record packet hash differs from the exported raw records")
    require(task1_entry_sha256(session_id, record) == record["entry_sha256"],
            "Served steps record levels differ from their entry hash")
    return packet, reads


def verify_messages(messages, events, trace, options):
    by_id = {message["message_id"]: message for message in messages}
    appended = {event["payload"].get("message_id"): event for event in events
                if event["event_type"] == "workspace_message_appended"}
    for message in messages:
        require(message["message_id"] in appended, "Persisted workspace message has no append event")
        event = appended[message["message_id"]]
        require(event["payload"].get("role") == message["role"]
                and event["payload"].get("seq") == message["seq"], "Workspace message/event join mismatch")
    if options.get("expectStarterPrompt"):
        starters = [message for message in messages if message.get("metadata", {}).get("interaction_type") == "starting_suggestion"]
        require(starters, "Browser starter prompt was not persisted")
        for starter in starters:
            require(starter["role"] == "candidate" and starter["created_by_actor"] == "candidate",
                    "Starter prompt submission actor mismatch")
        # The packet shows each message once, so a starter here is not person text.
        require(sorted(entry["body"] for entry in trace if entry["kind"] == "platform_prompt")
                == sorted(starter["body"] for starter in starters), "Scored steps packet lost the starter prompt label")
    choice = options.get("expectedChoice")
    answer_id = None
    if choice:
        answers = [message for message in messages if message.get("metadata", {}).get("interaction_type") == "question_answer"
                   and message["body"] == choice["text"]]
        require(len(answers) == 1, "Clicked choice was not persisted exactly once")
        answer = answers[0]
        answer_id = answer["message_id"]
        metadata = answer["metadata"]
        question = by_id.get(metadata.get("question_message_id"), {})
        require(answer["created_by_actor"] == "candidate" and question.get("created_by_actor") == "assistant",
                "Choice authorship mismatch")
        require(question.get("body") == choice["question"], "Clicked answer lost its assistant question")
        require(metadata.get("selected_option_id") == choice["optionId"], "Persisted selected option id differs from browser choice")
        require(any(option["id"] == choice["optionId"] and option["label"] == choice["text"]
                    and option.get("description") == choice["description"]
                    for option in question.get("metadata", {}).get("question", {}).get("options", [])),
                "Clicked answer lost its assistant option")
        asked = {entry["id"] for entry in trace if entry["kind"] == "ai_question" and entry["body"] == choice["question"]
                 and f"{choice['text']}: {choice['description']}" in [f"{o['label']}: {o['description']}" for o in entry["options"]]}
        picks = [entry for entry in trace if entry["kind"] == "person_answer" and entry.get("picked_option") == choice["text"]]
        require(len(picks) == 1 and picks[0]["answers"] in asked, "Scored steps packet lost the clicked decision attribution")
    return by_id, answer_id


def verify_models(calls, invocations, messages, events, score_runs, options, answer_id, smoke_score):
    starts = {event["payload"]["assistant_turn_id"]: event["payload"] for event in events
              if event["event_type"] == "assistant_turn_started"}
    tools = {row["invocation_id"]: row for row in invocations}
    workspace_calls = [call for call in calls if call.get("purpose") == "candidate_workspace_assistant_turn"]
    if options.get("expectModelLinks"):
        require(workspace_calls, "No real workspace model calls were recorded")
        require(invocations, "No real workspace tool invocations were recorded")
    for call in workspace_calls:
        turn = starts.get(call.get("assistant_turn_id"), {})
        request = messages.get(call.get("request_message_id"), {})
        require(turn and turn.get("request_message_id") == request.get("message_id")
                and request.get("role") == "candidate", "Model call lost its assistant-turn/request join")
        require(type(call.get("step_index")) is int and call["step_index"] >= 0, "Model call lost its step index")
        require(call.get("prompt_body_available") and call.get("prompt_messages"), "Real model prompt body missing")
        if call.get("tool_invocation_id"):
            tool = tools.get(call["tool_invocation_id"], {})
            require(tool and all(tool.get(key) == call.get(key) for key in ("assistant_turn_id", "request_message_id", "step_index")),
                    "Model call lost its tool-invocation join")
    if workspace_calls:
        for tool in invocations:
            require(any(call.get("tool_invocation_id") == tool["invocation_id"] for call in workspace_calls),
                    "Real tool invocation has no linked model call")
    if answer_id and options.get("expectModelLinks"):
        answering_calls = [call for call in workspace_calls if call["request_message_id"] == answer_id]
        require(answering_calls, "Clicked answer caused no real model request")
        choice = options["expectedChoice"]
        initial_call = next((call for call in answering_calls if call["step_index"] == 0), None)
        require(initial_call is not None, "Clicked answer has no initial real model call")
        user_messages = [message for message in initial_call["prompt_messages"] if message.get("role") == "user"]
        require(user_messages, "Clicked answer model call has no user prompt")
        prompt = prompt_text(user_messages[-1]["content"])
        require("## Current request\n" in prompt, "Clicked answer model prompt has no current request section")
        request = prompt.rsplit("## Current request\n", 1)[1]
        require(f"Agent question: {choice['question']}" in request, "Current request lost the assistant question")
        require(choice["description"] and f"User answer: {choice['text']} ({choice['description']})" in request,
                "Current request lost the chosen option description or short answer")
        question = messages[messages[answer_id]["metadata"]["question_message_id"]]
        for option in question["metadata"]["question"]["options"]:
            require(option["label"] in request and (not option.get("description") or option["description"] in request),
                    "Clicked answer model prompt lost the original option labels/descriptions")
    run_ids = {run["id"] for run in score_runs}
    scoring_calls = [call for call in calls if call.get("score_run_id")]
    if smoke_score:
        require(not scoring_calls, "Smoke steps scoring recorded model calls")
    elif options.get("expectModelLinks"):
        require(scoring_calls, "No real scoring model calls were recorded")
    for call in scoring_calls:
        require(call["score_run_id"] in run_ids, "Scoring model call lost its score-run join")
        run = next(run for run in score_runs if run["id"] == call["score_run_id"])
        require(call.get("job_id") == run.get("job_id"), "Scoring model call lost its job join")
    return len(workspace_calls), len(scoring_calls)


def verify_submission(events, revisions, artifacts, packet, reads, options):
    submitted = [event for event in events if event["event_type"] == "session_submitted"]
    require(len(submitted) == 1 and submitted[0]["payload"].get("source") == "candidate_submit",
            "Session was not submitted exactly once through the candidate journey")
    links = submitted[0]["payload"].get("workspace_deliverables", [])
    require(links, "Browser submission has no pinned workspace deliverables")
    by_revision = {row["revision_id"]: row for row in revisions}
    by_artifact = {row["artifact_id"]: row for row in artifacts}
    finals = {final["revision_uuid"]: final for final in packet["final"]}
    trace = packet["trace"]
    end = next(index for index, entry in enumerate(trace) if entry["kind"] == "submission")
    for link in links:
        require(link["artifact_id"] in by_artifact, "Submission artifact missing from raw export")
        revision = by_revision.get(link["revision_id"], {})
        require(revision.get("artifact_id") == link["artifact_id"] and revision.get("content_hash") == link["content_hash"],
                "Submission revision/hash join mismatch")
        final = finals.get(link["revision_id"])
        require(final, "Scored steps packet used another submission revision")
        if options.get("expectFinalView"):
            last_ai = max((index for index, entry in enumerate(trace[:end])
                           if entry["kind"] == "ai_revision" and entry.get("title") == final["title"]), default=-1)
            shown = tuple(f" ({mode}), showing {final['revision_id']}" for mode in ("preview", "source"))
            require(any(entry["kind"] == "viewed" and entry["label"].endswith(shown) for entry in trace[last_ai + 1:end]),
                    "Scored steps packet omitted the browser view of a submitted revision after the last AI change")
    if options.get("expectFinalView"):
        # final_reads counts every view mode; the per-link check above requires preview or source.
        require(all("viewed" in kinds for kinds in reads.values()), "Scoring final-read fact did not count the final browser views")
    if options.get("expectDeck"):
        require(any(is_deck(by_revision[link["revision_id"]]) for link in links), "Submitted deck was not preserved")
    manual = options.get("expectedManualText")
    if manual:
        require(any(row["created_by_actor"] == "candidate" and manual in json.dumps(row["content"], ensure_ascii=False)
                    for row in revisions), "Candidate manual edit was not persisted")
        require(any(manual in json.dumps(by_revision[link["revision_id"]]["content"], ensure_ascii=False)
                    for link in links), "Candidate manual edit was lost from submitted files")
    expected = options.get("expectedSubmittedText")
    if expected:
        marker_links = [link for link in links if expected in revision_text(by_revision[link["revision_id"]])]
        require(marker_links, "Live edited text is absent from the pinned submitted revisions")
        require(any(expected in (finals[link["revision_id"]]["body"] or "") for link in marker_links),
                "Scored steps packet lost the submitted live edit")
    return len(links)


def verify_employer_decks(client, session_id, score_result_id, events, revisions):
    from app.content.formats.output_html_v1 import markdown

    detail = client.get(f"/v1/employer/reports/{session_id}", step="read submitted employer deck")
    require(detail.get("session", {}).get("id") == session_id, "Employer report session linkage mismatch")
    report = detail.get("report")
    require(report and report.get("score_result", {}).get("id") == score_result_id,
            "Employer report current score result linkage mismatch")
    by_revision = {row["revision_id"]: row for row in revisions}
    links = next(event["payload"]["workspace_deliverables"] for event in events
                 if event["event_type"] == "session_submitted")
    deck_links = [link for link in links if is_deck(by_revision[link["revision_id"]])]
    require(deck_links, "Employer retention check has no submitted deck")
    for link in deck_links:
        matches = [row for row in detail["deliverables"] if row["id"] == link["artifact_id"]]
        require(len(matches) == 1, "Employer report lost or duplicated the submitted deck artifact")
        deck = matches[0]
        require(deck["session_id"] == session_id and deck["status"] == "submitted",
                "Employer deck submission/session linkage mismatch")
        # An output_html_v1 file reaches the employer as its Markdown, with no HTML view.
        require(deck["raw_content_retained"] is True and deck["content_html"] is None and deck["deck_unrenderable"] is False,
                "Employer deck content is unavailable, unrenderable or has an HTML view")
        require(deck["artifact_manifest"].get("content_mode") == "output_html_v1",
                "Employer deliverable lost the submitted deck mode")
        require(deck["content_markdown"] == markdown(by_revision[link["revision_id"]]["content"]),
                "Employer deck differs from the pinned submitted revision")


def verify(session_id, options):
    from scripts.research_export_client import download_research_export
    from scripts.seed_qa_session import load_local_runtime_env
    from scripts.generation_tooling import add_connection_arguments, client_from_args
    from app.services.export_serialization import served_score_rows
    from app.services.steps_smoke_transport import SMOKE_ROUTE

    load_local_runtime_env()
    parser = argparse.ArgumentParser()
    add_connection_arguments(parser)
    args = parser.parse_args([])
    client = client_from_args(args)
    principal_session = client.get("/v1/auth/session", step="read authenticated E2E principal")
    tenant_id = principal_session["organization_id"]
    detail = client.get(f"/v1/sessions/{session_id}", step="read E2E session")
    require(detail.get("id") == session_id, "Authenticated session readback scope mismatch")
    run_id = detail.get("policy", {}).get("assessment_run_id")
    require(run_id, "E2E session has no assessment run")
    require(detail.get("organization_id") == tenant_id, "Authenticated session organization differs from authenticated principal")
    jobs = persisted_jobs(principal_session, session_id)
    export_url = f"{client.base_url}/v1/assessment-runs/{run_id}/research-export"
    raw_response = download_research_export(export_url, kind="raw", headers=client.headers)
    raw_manifest, raw = archive_records(raw_response, "raw", run_id, tenant_id)
    derived_response = download_research_export(export_url, kind="derived", headers=client.headers)
    derived_manifest, derived = archive_records(derived_response, "derived", run_id, tenant_id)
    require(session_id in {row["session_id"] for row in raw_manifest["sessions"]}, "E2E session is absent from raw ZIP")
    verify_digests(raw_manifest, derived_manifest, raw["events"])
    scores = served_score_rows(own_rows(derived, "scores", session_id), derived_manifest, EvidenceFailure)
    score_runs = own_rows(derived, "score_runs", session_id)
    current_runs = [run for run in score_runs if run["is_current"] and run["status"] == "completed"]
    require(len(current_runs) == 1, "Browser submission has no unique completed current score run")
    current = current_runs[0]
    linked = [score for score in scores if score["score_run_id"] == current["id"]]
    require(len(linked) == 1, "Current score run has no single score result")
    score = linked[0]
    require(any(job["id"] == current["job_id"] and job["status"] == "completed" for job in jobs),
            "Current score run has no completed persisted session job")
    packet, reads = steps_packet(raw, session_id, score)
    feedback = [row for row in own_rows(derived, "feedback_instances", session_id) if row["score_run_id"] == current["id"]]
    require(feedback and any(row.get("displayed_at") for row in feedback), "Served/displayed feedback lost its current score-run join")
    reports = own_rows(derived, "reports", session_id)
    require(any((row.get("payload", {}).get("score_result") or {}).get("id") == score["score_result_id"] for row in reports),
            "Exported report lost its score result join")
    events = own_rows(raw, "events", session_id)
    messages, answer_id = verify_messages(own_rows(raw, "workspace_messages", session_id), events, packet["trace"], options)
    workspace_count, scoring_count = verify_models(own_rows(raw, "llm_calls", session_id),
        own_rows(raw, "workspace_tool_invocations", session_id), messages, events, score_runs, options, answer_id,
        score["session_record"]["pins"]["model_route"] == SMOKE_ROUTE)
    deliverable_count = verify_submission(events, own_rows(raw, "artifact_revisions", session_id),
                                         own_rows(raw, "artifacts", session_id), packet, reads, options)
    if options.get("expectDeck"):
        verify_employer_decks(client, session_id, score["score_result_id"], events,
                              own_rows(raw, "artifact_revisions", session_id))
    return {"exportKinds": ["raw", "derived"],
            "archiveMembersChecked": len(raw_manifest["files"]) + len(derived_manifest["files"]),
            "eventCount": len(events), "workspaceModelCalls": workspace_count, "scoringModelCalls": scoring_count,
            "toolInvocations": len(own_rows(raw, "workspace_tool_invocations", session_id)),
            "submittedDeliverables": deliverable_count,
            "jobs": [{key: job[key] for key in ("jobType", "status", "traceParent")} for job in jobs]}


if __name__ == "__main__":
    try:
        session_id = str(UUID(sys.argv[1]))
        options = json.loads(sys.argv[2])
        print(json.dumps(verify(session_id, options)))
    except EvidenceFailure as error:
        print(f"Evidence readback failed: {error}", file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        # Transport/database errors can include credentials or response bodies.
        print(f"Evidence readback failed: {type(error).__name__}", file=sys.stderr)
        sys.exit(1)

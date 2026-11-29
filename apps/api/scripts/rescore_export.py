"""Read frozen Candidate Workspace export packets for the prompt lab, without database reads or writes."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from app.projections.scoring_input import scoring_input
from app.projections.stream import StreamSlice, validate_stream_slice
from app.schemas.sessions import Session
from app.services.generation import _validate_rubric_dimensions
from app.services.instrument_snapshot import require_instrument_snapshot, rubric_from_snapshot
from app.services.score_job_inputs import _candidate_response_sections
from app.services.oral_responses import get_oral_defense_requirement
from scripts.mint_variant import load_manifest


def read_rows(directory: Path, name: str) -> list[dict]:
    path = directory / f"{name}.jsonl"
    if not path.is_file():
        # The participant splitter creates a file only when a row exists.
        # Verify missing change sets against the complete archive, not events.
        archive = directory.parents[2] / "raw/records" / f"{name}.jsonl"
        if name == "changesets" and archive.is_file():
            sid = one_row(directory, "sessions")["id"]
            return [row for line in archive.read_text().splitlines() if line.strip()
                    if (row := json.loads(line)).get("session_id") == sid]
        raise ValueError(f"export_field_unavailable:{name}")
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def one_row(directory: Path, name: str) -> dict:
    rows = read_rows(directory, name)
    if len(rows) != 1:
        raise ValueError(f"export_single_row_required:{name}")
    return rows[0]


class PackOverride:
    def __init__(self, pack_dir: Path):
        self.pack_dir = pack_dir
        self.metadata = {}
        self.notes = dict(pack_dir=str(pack_dir), manifest_sha256=None,
                          hooks={"1": 0, "2": 0}, rubric_bands_replaced=[])
        for attempt in (1, 2):
            directory = pack_dir / f"materials/attempt_{attempt}"
            if not directory.is_dir():
                continue
            reviewer = directory / "reviewer/facilitator_key.md.metadata.yaml"
            if not reviewer.is_file():
                raise ValueError(f"pack_override_metadata_missing:{reviewer}")
            metadata = {}
            for path in sorted(directory.rglob("*.metadata.yaml")):
                payload = yaml.safe_load(path.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError(f"pack_override_metadata_invalid:{path}")
                material_path = str(path.relative_to(directory)).removesuffix(".metadata.yaml")
                for key in (material_path, payload.get("path"), payload.get("id")):
                    if key:
                        metadata[key] = payload
                if path == reviewer:
                    self.notes["hooks"][str(attempt)] = len(payload.get("hooks", []))
            self.metadata[attempt] = metadata
        manifest_path = pack_dir / "manifest.yaml"
        try:
            manifest = load_manifest(manifest_path)
        except ValueError as exc:
            if str(exc).startswith("rubric_dimension_missing:"):
                raise ValueError(f"pack_override_rubric_mismatch:{str(exc).split(':', 1)[1]}") from exc
            raise
        # Generation builds RubricDimension objects with this mapping; snapshot
        # creation serializes the selected attempt's rubric, including swaps.
        self.bands = {dimension.key: dimension.score_bands for dimension in
                      _validate_rubric_dimensions(manifest["authored_content"]["rubric"])}
        self.notes["manifest_sha256"] = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

    def apply(self, instrument: dict, task: int) -> dict:
        attempt = instrument.get("attempt")
        attempt = (attempt.get("index") if isinstance(attempt, dict) else attempt) or task
        metadata = self.metadata.get(attempt)
        if metadata is None:
            path = self.pack_dir / f"materials/attempt_{attempt}/reviewer/facilitator_key.md.metadata.yaml"
            raise ValueError(f"pack_override_metadata_missing:{path}")
        instrument = copy.deepcopy(instrument)
        for material in instrument["pack"]["materials"]:
            existing = material.get("metadata", {})
            replacement = metadata.get(existing.get("path")) or metadata.get(material.get("id"))
            if replacement is not None:
                material["metadata"] = {**existing, **copy.deepcopy(replacement)}
        keys = set(self.notes["rubric_bands_replaced"])
        for dimension in instrument["rubric"]["dimensions"]:
            key = dimension["key"]
            if key not in self.bands:
                raise ValueError(f"pack_override_rubric_mismatch:{key}")
            dimension["score_bands"] = dict(self.bands[key])
            keys.add(key)
        self.notes["rubric_bands_replaced"] = sorted(keys)
        return instrument


@dataclass
class Packet:
    pid: str
    task: int
    directory: Path
    session: Session
    stream: StreamSlice
    rubric: object
    projected: object
    identities: set[str]


def load_packet(pid: str, task: int, directory: Path, pack_override: PackOverride | None = None) -> Packet:
    raw_session = one_row(directory, "sessions")
    session = Session.model_validate(raw_session)
    if session.policy.get("workspace_runtime") != "candidate_workspace":
        raise ValueError("export_field_unavailable:non_workspace_deliverables")
    if get_oral_defense_requirement(session).weight:
        raise ValueError("export_field_unavailable:oral_bundle")
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    if pack_override is not None:
        instrument = pack_override.apply(instrument, task)
        session = session.model_copy(update={"instrument_snapshot": instrument})
    rubric = rubric_from_snapshot(instrument)
    # The protocol test below matches a stored value: a Study 1 export packet carries its context items.
    stream = StreamSlice(
        session_id=str(session.id), tenant_id=session.tenant_id,
        events=sorted(read_rows(directory, "events"), key=lambda row: row["stream_position"]),
        messages=sorted(read_rows(directory, "workspace_messages"), key=lambda row: row["seq"]),
        artifact_revisions=sorted(read_rows(directory, "artifact_revisions"), key=lambda row: (row["created_at"], row["revision_number"])),
        change_sets=sorted(read_rows(directory, "changesets"), key=lambda row: row["created_at"]),
        llm_call_records=sorted(read_rows(directory, "llm_calls"), key=lambda row: (row["created_at"], row["id"])),
        context_items=sorted(read_rows(directory, "workspace_context_items"), key=lambda row: (row["created_at"], row["context_item_id"]))
            if instrument.get("flow_config", {}).get("scoring_protocol") == "moves_v1"
            and (directory / "workspace_context_items.jsonl").is_file() else [],
    )
    validate_stream_slice(stream)
    projected = scoring_input(
        stream, session=session, task_prompt=str(instrument["task_prompt"]), memory_context=None,
        rubric=rubric.model_dump(mode="json"), task_family_version=str(instrument["task_family"]["version"]),
        deliverable_text="", oral_bundle=None,
        candidate_response_sections=_candidate_response_sections(session, deliverable_text="", oral_bundle=None),
    )
    if not projected.score_input:
        raise ValueError("export_field_unavailable:final_response")
    identities = set()
    for row in [raw_session, session.policy, *read_rows(directory, "participants")]:
        for key in ("candidate_id", "participant_label", "participant_name", "candidate_name", "participant_email"):
            value = row.get(key)
            if isinstance(value, str) and len(value.strip()) > 2 and not re.fullmatch(r"P\d+", value):
                identities.add(value.strip())
    return Packet(pid, task, directory, session, stream, rubric, projected, identities)


def stored_prompt(call: dict) -> str:
    messages = call.get("prompt_messages")
    if not isinstance(messages, list):
        raise ValueError("export_field_unavailable:prompt_messages")
    return next(message["content"] for message in messages if message["role"] == "user")

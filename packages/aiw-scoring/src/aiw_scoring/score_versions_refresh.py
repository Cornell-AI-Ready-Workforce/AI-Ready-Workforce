"""Verify copied official answers and their per-session request receipts before export."""

import json
from pathlib import Path

from aiw_scoring.engine_rerun import RerunRefusal, check_source
from aiw_scoring.engine_rerun_checks import kept_requests
from aiw_scoring.hashes import digest
from aiw_scoring.saved_inputs import run_facts, safe_path
from aiw_scoring.score_versions_chunks import ScoreVersionRefusal
from aiw_scoring.score_versions_pins import package_draft15


def check_sources(config):
    spec = package_draft15().rubric
    sources, seen = config.get("source_runs"), set()
    if not isinstance(sources, list) or not sources:
        raise ScoreVersionRefusal("score_versions_kept_source_invalid")
    packets = Path(config["packets_root"])
    for entry in sources:
        root = Path(entry["root"])
        raw = safe_path(root / entry["run"] / "config.json").read_bytes()
        if digest(raw) != entry["config_sha256"]:
            raise ScoreVersionRefusal("score_versions_kept_source_changed")
        source = json.loads(raw)
        try:
            check_source(spec, source, 'discernment')
        except RerunRefusal:
            raise ScoreVersionRefusal('score_versions_kept_source_invalid') from None
        facts = run_facts(root, dict(facts_sha256=source["sha256"]))
        for sid in entry["sessions"]:
            if sid in seen or sid not in source["sessions"]:
                raise ScoreVersionRefusal("score_versions_kept_source_invalid")
            seen.add(sid)
            raw = safe_path(packets / sid / "packet.md").read_bytes()
            if digest(raw) != config["sha256"]["packets"][sid]["packet.md"]:
                raise ScoreVersionRefusal("score_versions_kept_request_mismatch")
            try:
                found = kept_requests(spec, source, sid, raw.decode(), facts[source["tasks"][sid]])
            except RerunRefusal:
                raise ScoreVersionRefusal("score_versions_kept_request_mismatch") from None
            if found != config.get("kept_requests", {}).get(sid):
                raise ScoreVersionRefusal("score_versions_kept_request_mismatch")
    if seen != set(config["sessions"]):
        raise ScoreVersionRefusal("score_versions_kept_source_invalid")

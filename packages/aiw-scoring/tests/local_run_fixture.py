"""Shared parts of the engine_local_run tests: synthetic snapshot sessions, the shipped
draft 13 package and stub judges. No real data and no network."""

import json
import zipfile

from draft7_fixture import empty
from rerun_fixture import CODE
from test_engine_packet import A1, A2, B1, write_snapshot
from test_engine_score import Stub, snapshot_rows

from aiw_scoring import engine_rerun_run
from aiw_scoring.engine_local_run import run_local
from aiw_scoring.engine_runner import Response
from aiw_scoring.engine_saved import score_run
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS
from aiw_scoring.score_versions_build import build
from aiw_scoring.score_versions_pins import package_draft13

RUBRIC = SCHEMAS / "study1-draft13.json"
RUN = "local-run-1"
ROUTE = "3" * 64
SESSIONS = sorted([A1, A2, B1])


def contents():
    """A valid answer for every dimension on each synthetic packet."""
    rows = {dim: empty(dim) for dim in DIMENSIONS}
    rows["description"]["des_off_topic"] = []
    # Each synthetic packet holds one hand edit, revision R3.
    rows["diligence"]["dil_hand_edits"] = [dict(act="R3", effect="neither", tie=None)]
    return {dim: json.dumps(value) for dim, value in rows.items()}


class Broken(Stub):
    """A judge whose Diligence answers fail the schema; the other 3 answers are valid."""

    def __init__(self):
        super().__init__(dict(contents(), diligence="{}"))


class Failing(Stub):
    """A judge whose Diligence calls get one HTTP status; the other 3 answers are valid."""

    def __init__(self, status):
        super().__init__(contents())
        self.status = status

    def send(self, body):
        reply = super().send(body)
        name = json.loads(body)["response_format"]["json_schema"]["name"]
        return Response(self.status, b"{}") if name == "diligence_steps" else reply


def asked(bodies, dim):
    """The number of judge calls for one dimension."""
    names = [json.loads(body)["response_format"]["json_schema"]["name"] for body in bodies]
    return names.count(f"{dim}_steps")


def add_scores(snapshot_dir, sids):
    """Add a derived score row for each session and re-pin the derived archive, so the
    sessions are scored (test_score_versions_cli.score_preview, for several sessions)."""
    path, scores = snapshot_dir / "derived.zip", "records/scores.jsonl"
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    rows = [json.dumps(dict(session_id=sid, session_record=None)).encode() for sid in sids]
    members[scores] = b"\n".join([*members[scores].splitlines(), *rows]) + b"\n"
    manifest = json.loads(members["manifest.json"])
    manifest["files"][scores]["sha256"] = digest(members[scores])
    members["manifest.json"] = json.dumps(manifest).encode()
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    pins = json.loads((snapshot_dir / "sha256.json").read_text())
    pins["sha256"]["derived.zip"] = digest(path.read_bytes())
    (snapshot_dir / "sha256.json").write_text(json.dumps(pins))


def make_world(tmp_path, monkeypatch, rows=None):
    """(runs root, snapshot) for the world fixture of each test file. write_snapshot scores
    A1; add_scores scores A2 and B1."""
    monkeypatch.setattr(engine_rerun_run, "provenance", lambda: dict(CODE))
    snapshot = write_snapshot(tmp_path / "aiw-run-synthetic", rows or snapshot_rows())
    add_scores(snapshot, [A2, B1])
    return tmp_path / "runs", snapshot


def stubs(broken=(), calls=None):
    """transport_for: the valid stub, or Broken for the sessions in ``broken``."""

    def transport_for(sid):
        if calls is not None:
            calls.append(sid)
        return Broken() if sid in broken else Stub(contents())

    return transport_for


def run(plan, transport_for, **options):
    options = dict(base_url_sha256=ROUTE, sleep=lambda _delay: None, jitter="low", **options)
    return run_local(plan, RUN, transport_for, **options)


def journal(runs):
    return [json.loads(line) for line in (runs / RUN / "calls.jsonl").read_bytes().splitlines()]


def hash_build(saved, runs):
    return build(
        saved,
        runs,
        order_rule="hash",
        manifest=None,
        engine_sha="0123456789ab",
        family_ids=["family-1"],
        package=package_draft13(),
    )


def saved_and_built(tmp_path, runs, name):
    """engine_score_saved, then the hash build; returns the build bundles."""
    saved = tmp_path / f"saved-{name}"
    score_run(runs, RUN, saved, RUBRIC)
    return hash_build(saved, runs)

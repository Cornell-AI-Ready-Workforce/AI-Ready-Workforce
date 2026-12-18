"""Run one planned dimension, preserving copied answers and the legacy retry policy.

The folder sits in the source runs root (engine_score_saved reads index.csv and facts/
there) and is created exclusively; resume=True reopens it only when the saved config
equals the new one. It holds config.json, calls.jsonl, the selected dimension's answers and
derived cells, and byte copies of the source answers and derived cells of the other three
dimensions. engine_runner.run_dimension runs each session behind the caller's transport,
with the legacy limits and one recovery pass. At accept the legacy derive writes the
derived cell and checks the named engine derivation. Discernment writes the new engine's
cell and publishes a text-free scored/ receipt when complete. Each call row goes to calls.jsonl (the
engine_runner record callback); the accepted row waits for the answer files, as in the
legacy runner. A resumed run skips every session whose latest call row is accepted and
whose answer and derived files exist; it deletes the Description answer and derived cell
of each other session first, so a session that fails again leaves no cell for
engine_score_saved. Call rows hold no prompt or answer text: the
journal keeps numbers, null and short tokens, and the sha256 of any other value. A dry-run
folder name starts with dryrun-; a real run folder name does not.
"""

import json
import math
import os
import random
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from aiw_scoring.engine_rerun import DIMENSION, STEPS_VERSION, RerunRefusal
from aiw_scoring.engine_runner import DimensionRequest, Response, run_dimension
from aiw_scoring.engine_score import derive_cell
from aiw_scoring.hashes import digest
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.saved_inputs import identifier, safe_path
from aiw_scoring.scorer_execution import cancellation_signals
from aiw_scoring.step_derive import derive
from aiw_scoring.step_schema import question_ids
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_io import answer_path, outside_git, sync_file, write_json
from aiw_scoring.step_scorer_log import repair_tail, run_lock
from aiw_scoring.step_scorer_start import provenance

FATAL_STOPS = ("transport_circuit_open", "tls_verify_failed", "authentication_failed")
PROGRESS_SECONDS = 60
DRY_PREFIX = "dryrun-"
# A journal string stays only as a short token of these characters.
TOKEN = re.compile(r"[A-Za-z0-9._:/@+=$\[\]-]{1,80}")


class SavedAnswerStub:
    """An explicit wire stub, or the legacy source Description with des_off_topic added."""

    def __init__(self, plan, sid, answers=None):
        path = (answer_path(plan.root / plan.source_run, sid, plan.dimension, 1)
                if answers is None else answers / f"{sid}.json")
        answer = json.loads(safe_path(path).read_bytes())
        if plan.dimension == DIMENSION:
            answer.setdefault("des_off_topic", [])
        reply = {"choices": [{"message": {"content": json.dumps(answer)}}]}
        self.reply = json.dumps(reply).encode()

    def send(self, body):
        return Response(200, self.reply)


def run_config(plan, *, dry_run, base_url_sha256=None):
    """The new run receipt: the plan config plus the mode, code and route receipts."""
    if dry_run == (base_url_sha256 is not None):
        raise RerunRefusal("engine_rerun_route_receipt")
    config = dict(plan.config, dry_run=dry_run, code=provenance())
    if not dry_run:
        config["base_url_sha256"] = base_url_sha256
    return config


def scrub(value, usage=False):
    """A journal copy without free text. Null, booleans, ints, finite floats and TOKEN
    strings stay; under usage only ints and null stay. Any other value becomes "sha256:"
    plus the sha256 of its JSON. Dicts and lists keep their shape; keys follow the
    string rule."""
    if isinstance(value, dict):
        return {scrub(str(key)): scrub(item, usage) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub(item, usage) for item in value]
    kept = (
        value is None
        or (isinstance(value, int) and not (usage and isinstance(value, bool)))
        or (not usage and isinstance(value, float) and math.isfinite(value))
        or (not usage and isinstance(value, str) and TOKEN.fullmatch(value) is not None)
    )
    return value if kept else "sha256:" + digest(json.dumps(value).encode())


class Journal:
    """calls.jsonl, appended and synced one row at a time, like the legacy record. The
    engine_runner rows stay as they are; only the journal copy is scrubbed."""

    def __init__(self, path, backend, dimension=DIMENSION):
        self.path, self.backend, self.lock = path, backend, threading.Lock()
        self.dimension = dimension

    def write(self, sid, row, recovery):
        row = dict(row, session=sid, repeat=1, backend=self.backend)
        if recovery:
            row["recovery"] = True
        row = {scrub(key): scrub(value, key == "usage") for key, value in row.items()}
        line = json.dumps(row, allow_nan=False) + "\n"
        with self.lock:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as file:
                file.write(line)
                file.flush()
                sync_file(file.fileno())

    def latest(self):
        """The last row of each session, after the legacy tail repair."""
        if not self.path.exists():
            return {}
        repair_tail(self.path)
        rows = [json.loads(line) for line in self.path.read_bytes().splitlines() if line.strip()]
        return {row["session"]: row for row in rows if row.get("dimension") == self.dimension}


def open_run(plan, run_name, config, resume, output_root=None):
    """Create the run folder exclusively, or reopen it for resume with an equal config."""
    out = (plan.root if output_root is None else output_root) / identifier(run_name)
    safe_path(out)
    outside_git(out)
    if output_root is not None and not resume:
        out.parent.mkdir(parents=True, exist_ok=True)
    if resume:
        try:
            saved = json.loads(safe_path(out / "config.json").read_bytes())
        except OSError, ValueError:
            raise RerunRefusal("engine_rerun_resume_config_missing") from None
        # A dry-run folder never resumes as a real run, and a real folder never as a dry run.
        if saved.get("dry_run") is not config["dry_run"]:
            raise RerunRefusal("engine_rerun_resume_mode_changed")
    if config["dry_run"] != run_name.startswith(DRY_PREFIX):
        raise RerunRefusal("engine_rerun_dry_run_name")
    if not resume:
        try:
            out.mkdir()
        except FileExistsError:
            raise RerunRefusal("engine_rerun_output_exists") from None
        # Written at once: a crash before the first call leaves a folder resume accepts.
        write_json(out / "config.json", config)
        return out
    if saved != config:
        raise RerunRefusal("engine_rerun_resume_config_changed")
    return out


def write_cell(spec, out, sid, dim, answer, facts, context, schema, *, final_count, cells):
    """Write one accepted answer's wire answer to answers/<sid>/, then its legacy derived
    cell to <cells>/<dim>.r1.json. The draft 13 derivation on spec must pass first."""
    if dim == "discernment" and spec.specification.get("derivation", {}).get("candidates_contract"):
        derived = derive_cell(spec, dim, answer, facts, context)
    else:
        derived = derive(dim, answer, facts, final_count, STEPS_VERSION,
                         {**context, "session_id": sid})
        derive_cell(spec, dim, answer, facts, context)
    wire = question_ids(answer, wire_schema(schema), to_wire=True)
    write_json(answer_path(out, sid, dim, 1), wire)
    write_json(cells / f"{dim}.r1.json", derived)


def copy_sources(plan, out):
    """Byte copies of the kept dimensions; an existing copy must equal its source."""
    for relative, sha in plan.copies.items():
        raw = safe_path(plan.copy_paths[relative]).read_bytes()
        if digest(raw) != sha:
            raise RerunRefusal("engine_rerun_source_changed")
        target = out / relative
        if target.exists():
            if target.read_bytes() != raw:
                raise RerunRefusal("engine_rerun_copy_changed")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(raw)


class Rerun:
    def __init__(self, plan, out, config, transport_for, journal, sleep, jitter):
        self.plan, self.out, self.config = plan, out, config
        self.transport_for, self.journal = transport_for, journal
        self.control = RunControl()
        self.sleep = self.control.cancelled.wait if sleep is None else sleep
        self.jitter, self.code_errors = jitter, set()

    @property
    def dimension(self):
        return self.config["rerun_dimensions"][0]

    def code_failure(self, sid, exc, recovery, row=None):
        """The legacy code_failure row: the failed call's row, or an execution row."""
        self.code_errors.add(sid)
        self.control.stop("code_failure")
        base = dict(
            dimension=self.dimension, attempt_kind="execution", validation="not_run",
            usage={}, call_ms=0
        )
        error = {"field": "$code", "error": f"code:{type(exc).__name__}"}
        row = dict(row or base, result="code_error", errors=[error])
        self.journal.write(sid, row, recovery)

    def score(self, sid, budget=None, recovery=False):
        task = self.config["tasks"][sid]
        facts, context = self.plan.facts[task], self.config["ai_failure_context"][sid]
        request = DimensionRequest(
            self.dimension,
            self.config["model"],
            self.config["reasoning_effort"],
            facts,
            context,
            self.config["scorer"],
            rubric=self.plan.spec,
            candidates=self.plan.tables.get(sid),
        )

        def record(row):
            # The accepted row waits for the answer files (written below).
            if row["result"] != "accepted":
                self.journal.write(sid, row, recovery)

        try:
            result = run_dimension(
                request,
                self.plan.messages[sid],
                self.plan.schemas[task],
                self.transport_for(sid),
                sleep=self.sleep,
                jitter=self.jitter,
                budget=budget,
                control=self.control,
                record=record,
                wire=self.plan.wires.get(task),
            )
        except Exception as exc:
            self.code_failure(sid, exc, recovery)
            return None
        if result.answer is not None:
            try:
                write_cell(
                    self.plan.spec,
                    self.out,
                    sid,
                    self.dimension,
                    result.answer,
                    facts,
                    context,
                    self.plan.schemas[task],
                    final_count=self.config["final_count"],
                    cells=self.out / "derived" / sid,
                )
            except Exception as exc:
                # As the legacy runner does, the accepted call's row becomes the code_error row.
                self.code_failure(sid, exc, recovery, result.stages[-1])
                return None
            self.journal.write(sid, result.stages[-1], recovery)
        return result

    def drain(self, jobs, done):
        """Run jobs (sid, budget, recovery) on max_workers threads; print progress counts."""
        results = {}
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {pool.submit(self.score, *job): job[0] for job in jobs}
            remaining, last = set(futures), time.monotonic()
            while remaining:
                finished, remaining = wait(remaining, timeout=1, return_when=FIRST_COMPLETED)
                for future in finished:
                    results[futures[future]] = future.result()
                if time.monotonic() - last >= PROGRESS_SECONDS:
                    last = time.monotonic()
                    accepted = sum(r is not None and r.answer is not None for r in results.values())
                    progress = dict(progress=done + len(results), accepted=accepted)
                    print(json.dumps(progress), flush=True)
        return results

    def run(self, pending, max_workers):
        self.max_workers = max_workers
        with cancellation_signals(self.control.cancelled):
            results = self.drain([(sid, None, False) for sid in pending], 0)
            again = [
                (sid, result.budget, True)
                for sid, result in results.items()
                if result is not None and result.answer is None and result.recoverable
            ]
            if again and not self.control.cancelled.is_set():
                results.update(self.drain(again, len(results) - len(again)))
        return results


def summary(rerun, sessions, pending, results, journal_rows):
    """The exit code (legacy finalize rules) and text-free counts."""
    recovered = {row["session"] for row in journal_rows if row.get("recovery")}
    accepted = sum(r is not None and r.answer is not None for r in results.values())
    failures = len(pending) - accepted
    stop = rerun.control.reason if rerun.control.cancelled.is_set() else None
    cancelled = sum(r is not None and r.failure == stop for r in results.values()) if stop else 0
    code = (
        3
        if rerun.code_errors
        else 2
        if stop in FATAL_STOPS
        else 130
        if stop
        else 0
        if failures == 0
        else 2
        if failures == len(pending) or failures * 100 > len(sessions)
        else 1
    )
    return code, dict(
        sessions=len(sessions),
        skipped=len(sessions) - len(pending),
        accepted=accepted,
        failed=failures - len(rerun.code_errors) - cancelled,
        cancelled=cancelled,
        code_errors=len(rerun.code_errors),
        stop_reason=stop,
        # Every judge call in calls.jsonl, from every invocation on this folder.
        journal_calls=sum("nonce" in row and "call_ms" in row for row in journal_rows),
        recovered=sum(
            r is not None and r.answer is not None and sid in recovered
            for sid, r in results.items()
        ),
    )


def run_rerun(
    plan,
    run_name,
    transport_for,
    *,
    dry_run,
    base_url_sha256=None,
    resume=False,
    max_workers=128,
    sleep=None,
    jitter=random.uniform,
    output_root=None,
):
    """Run the plan into <runs root>/<run_name>; return (exit code, text-free summary).

    ``transport_for(sid)`` gives the session's transport; it is called once per run of a
    session, from worker threads. A dry run passes saved_answer_stubs(plan) and no route
    receipt; a real run passes the LiteLLM transport and base_url_sha256.
    """
    if type(max_workers) is not int or max_workers < 1:
        raise RerunRefusal("engine_rerun_max_workers_invalid")
    config = run_config(plan, dry_run=dry_run, base_url_sha256=base_url_sha256)
    out = open_run(plan, run_name, config, resume, output_root)
    with run_lock(out):
        journal = Journal(out / "calls.jsonl", "stub" if dry_run else config["backend"],
                          plan.dimension)
        copy_sources(plan, out)
        latest = journal.latest()
        sessions = config["sessions"]
        pending = [
            sid
            for sid in sessions
            if not (
                latest.get(sid, {}).get("result") == "accepted"
                and answer_path(out, sid, plan.dimension, 1).is_file()
                and (out / "derived" / sid / f"{plan.dimension}.r1.json").is_file()
            )
        ]
        # As in run_local; the byte copies of the kept dimensions stay.
        for sid in pending:
            for path in (
                answer_path(out, sid, plan.dimension, 1),
                out / "derived" / sid / f"{plan.dimension}.r1.json",
            ):
                safe_path(path).unlink(missing_ok=True)
        rerun = Rerun(plan, out, config, transport_for, journal, sleep, jitter)
        results = rerun.run(pending, max_workers)
        raw = journal.path.read_bytes() if journal.path.exists() else b""
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        code, counts = summary(rerun, sessions, pending, results, rows)
        if code == 0 and plan.dimension == "discernment":
            from aiw_scoring.engine_saved import score_run

            score_run(out.parent, run_name, out / "scored", plan.spec)
    return code, dict(run=run_name, dry_run=dry_run, **counts)


def saved_answer_stubs(plan, answers=None):
    """The dry-run transport_for: one SavedAnswerStub per session."""
    if plan.dimension == "discernment" and answers is None:
        raise RerunRefusal("engine_rerun_stub_answers_required")
    stubs = {sid: SavedAnswerStub(plan, sid, answers) for sid in plan.config["sessions"]}
    return stubs.__getitem__

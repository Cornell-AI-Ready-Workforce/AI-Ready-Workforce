"""Score selected snapshot sessions on all 4 dimensions with the package draft 13 rubric.

The local path of the version import: plan_local
reads the sessions that score_versions select chose from a research export snapshot,
renders each packet in the L494 hash dimension order and builds every context first.
run_local then scores each session with engine_score.score_session behind the caller's
transport, in the engine_rerun_run run layout: <runs root>/<run>/config.json, calls.jsonl,
and the wire answers and legacy derived cells of the 4 dimensions. engine_score_saved
then scores the folder, and score_versions build --order-rule hash takes its result.

The runs root holds index.csv and facts/ (byte copies of the shipped facts sheets), as
engine_score_saved reads them; an existing root file must equal the planned bytes, so one
runs root holds the runs of one session list. The model route and reasoning effort are the
lab re-run values. A resumed run skips every session whose 4 dimensions have an accepted
latest call row and their answer and derived files; any other session is scored again on
all 4 dimensions, in the run and in the recovery pass; its earlier answer and derived files
are deleted first. A scored session writes its wire answers, then its call rows, then its
derived cells: they go to a staging folder that becomes derived/<sid> in one rename, so a
session that fails or stops early has no derived folder and engine_score_saved refuses the
run. Errors are fixed codes.
"""

import csv
import io
import json
import random
import shutil
from dataclasses import dataclass
from pathlib import Path

from aiw_scoring.archive import Snapshot, SnapshotError, packet_inputs_from_snapshot
from aiw_scoring.engine_request import LEGACY_REASONING_EFFORT
from aiw_scoring.engine_rerun import STEPS_VERSION, RerunRefusal, select_sessions
from aiw_scoring.engine_rerun_run import (
    Journal,
    Rerun,
    open_run,
    run_config,
    summary,
    write_cell,
)
from aiw_scoring.engine_score import (
    check_facts,
    check_scorer,
    facts_overlay,
    prepare_session,
    score_session,
    session_dimension_order,
)
from aiw_scoring.hashes import digest
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import DIMENSIONS, _package_root, _read, read_json
from aiw_scoring.saved_inputs import safe_path
from aiw_scoring.score_versions_pins import RUBRIC_REVISION, package_draft13
from aiw_scoring.score_versions_select import sessions_to_score
from aiw_scoring.step_context_contract_v6 import validate_context
from aiw_scoring.step_scorer_io import answer_path, outside_git
from aiw_scoring.step_scorer_log import repair_tail, run_lock
from aiw_scoring.version_pins import SHEETS

FORMAT = "engine_local_v1"
# The lab gateway route of the draft 13 re-run (wire-s9 F3; model_catalog alias of
# gemini/gemini-4-argon). The reasoning effort is the lab value, never lowered (L320).
MODEL = "nto.gemini-4-argon"
# Recovery Day sessions are the scenario of the study1 binding the package rubric binds.
SCENARIO = "study1"
# The legacy final_count of a steps_version 6 run config (the removed step_scorer_prepare.prepare).
FINAL_COUNT = 2
# The execution row of a session that failed in code (engine_rerun_run.code_failure).
EXECUTION: dict = dict(
    dimension=None, attempt_kind="execution", validation="not_run", usage={}, call_ms=0
)


@dataclass(frozen=True)
class LocalPlan:
    """Every input of the local run, built before any call or write.

    ``config`` is the run receipt without the mode keys that run_config adds. ``files``
    maps each runs root file to its bytes. ``inputs`` holds each session's records and
    Task 1 context; ``sheets``, ``facts`` and ``schemas`` are per task.
    """

    root: Path
    config: dict
    files: dict
    rubric: object
    inputs: dict
    sheets: dict
    facts: dict
    schemas: dict


@dataclass(frozen=True)
class Outcome:
    """One session's result in the Rerun shape: ``answer`` is the levels when all 4
    dimensions accepted; ``budget`` maps each failed dimension to its AttemptBudget."""

    answer: dict | None
    failure: str | None
    recoverable: bool
    budget: dict


def index_csv(rows):
    """index.csv: the session, its task and the Packet.index_fields columns."""
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


def plan_local(runs_root, snapshot_dir, sessions) -> LocalPlan:
    """Check the session list against the snapshot and build every packet and context.

    ``sessions`` is the score_versions select list: ids of scored, non-preview sessions
    of the snapshot. The packet masks use every such session as the cohort, as the lab
    build did. Nothing is written.
    """
    if not isinstance(sessions, list):
        raise RerunRefusal("engine_rerun_sessions_invalid")
    try:
        eligible = sessions_to_score(snapshot_dir, [])
    except SnapshotError:
        raise RerunRefusal("engine_local_snapshot_invalid") from None
    selected = select_sessions(eligible, sessions)
    inputs = packet_inputs_from_snapshot(snapshot_dir, selected, eligible)
    package = package_draft13()
    rubric = package.rubric
    binding, scorer = rubric.binding, check_scorer(rubric)
    root = _package_root()
    raw = {task: _read(root, path) for task, path in SHEETS.items()}
    sheets = {task: read_json(value) for task, value in raw.items()}
    overlay = facts_overlay(binding)
    facts = {task: check_facts(rubric, task, sheet, overlay) for task, sheet in sheets.items()}
    schemas = {task: generate_prompts(rubric, value).schemas for task, value in facts.items()}
    tasks, orders, contexts, packets, rows = {}, {}, {}, {}, []
    for sid in selected:
        records, task1 = inputs[sid]
        if records.task not in facts:
            raise RerunRefusal("engine_local_task_invalid", session=sid)
        effective = facts[records.task]
        order = session_dimension_order(sid)
        # The run config pins each packet and context before the first call. run_local
        # refuses a scored session whose packet or context differs from these.
        prepared = prepare_session(
            records, rubric=rubric, effective=effective, dimension_order=order, task1=task1
        )
        packet, context = prepared.packet, prepared.context
        validate_context(sid, context, effective, scorer=scorer)
        tasks[sid], orders[sid], contexts[sid] = records.task, list(order), context
        packets[sid] = {"packet.md": digest(packet.text.encode())}
        rows.append(dict(session_id=sid, task=records.task, **packet.index_fields()))
    index = index_csv(rows)
    renders = package.renders[RUBRIC_REVISION]
    receipts = {
        f"{dim}_{part}_sha256": {str(t): renders[f"task{t}"][dim][key] for t in facts}
        for dim in DIMENSIONS
        for part, key in (("prompt", "instructions"), ("schema", "schema"))
    }
    config = dict(
        version=1,
        format=FORMAT,
        scorer=scorer,
        steps_version=STEPS_VERSION,
        dimensions=list(DIMENSIONS),
        rerun_dimensions=list(DIMENSIONS),
        order_rule="hash",
        dimension_orders=orders,
        model=MODEL,
        backend="litellm",
        reasoning_effort=LEGACY_REASONING_EFFORT,
        final_count=FINAL_COUNT,
        sessions=selected,
        tasks=tasks,
        ai_failure_context=contexts,
        packet_ids={sid: context["packet_ids"] for sid, context in contexts.items()},
        sha256=dict(
            index=digest(index),
            facts={str(t): digest(value) for t, value in raw.items()},
            effective_facts={
                str(t): digest(json.dumps(value, sort_keys=True).encode())
                for t, value in facts.items()
            },
            packets=packets,
        ),
        rubric=dict(
            revision=rubric.specification["revision"],
            sha256=rubric.sha256,
            template_sha256={str(t): renders[f"task{t}"]["template"] for t in facts},
            **receipts,
        ),
        snapshot=Snapshot(Path(snapshot_dir)).digests(),
    )
    files = {"index.csv": index}
    files.update({f"facts/facts-sheet-v1-task{t}.json": value for t, value in raw.items()})
    # A resume compares the saved JSON config with this one, so it holds JSON values only.
    config = json.loads(json.dumps(config))
    return LocalPlan(Path(runs_root), config, files, rubric, inputs, sheets, facts, schemas)


def sync_root(plan, *, write):
    """Refuse a runs root file that differs from the plan; with write, add missing ones."""
    for name, raw in plan.files.items():
        path = safe_path(plan.root / name)
        if path.exists():
            if path.read_bytes() != raw:
                raise RerunRefusal("engine_local_root_changed")
        elif write:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(raw)


def staging(out, sid):
    """The folder that holds a session's derived cells until it becomes derived/<sid>."""
    return out / "derived" / f".{sid}.staging"


def journal_rows(path):
    """Every calls.jsonl row. Journal.latest is not used: it keeps only the Description
    rows of the one-dimension re-run."""
    raw = path.read_bytes() if path.exists() else b""
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


class LocalRun(Rerun):
    """Rerun with one task per session: score_session over the 4 dimensions."""

    def code_failure(self, sid, exc, recovery, row=None):
        super().code_failure(sid, exc, recovery, row or EXECUTION)

    def write(self, sid, scored, cells):
        """The wire answers to answers/<sid>/ and the derived cells to the staging folder."""
        context = self.config["ai_failure_context"][sid]
        pinned = self.config["sha256"]["packets"][sid]["packet.md"]
        if (
            digest(scored.packet.text.encode()) != pinned
            or json.loads(json.dumps(scored.context)) != context
        ):
            raise ValueError("engine_local_packet_changed")
        cells.mkdir(parents=True)
        facts, schemas = self.plan.facts[scored.task], self.plan.schemas[scored.task]
        for dim, run in scored.runs.items():
            write_cell(
                self.plan.rubric,
                self.out,
                sid,
                dim,
                run.answer,
                facts,
                context,
                schemas[dim],
                final_count=FINAL_COUNT,
                cells=cells,
            )

    def score(self, sid, budget=None, recovery=False):
        records, task1 = self.plan.inputs[sid]
        cells = staging(self.out, sid)
        try:
            try:
                scored = score_session(
                    records,
                    facts=self.plan.sheets[records.task],
                    rubric=self.plan.rubric,
                    scenario_id=SCENARIO,
                    transport=self.transport_for(sid),
                    model=self.config["model"],
                    reasoning_effort=self.config["reasoning_effort"],
                    dimension_order=self.config["dimension_orders"][sid],
                    task1=task1,
                    sleep=self.sleep,
                    jitter=self.jitter,
                    budget=budget,
                    control=self.control,
                    max_workers=1,
                )
                failed = [dim for dim, run in scored.runs.items() if run.answer is None]
                if not failed:
                    self.write(sid, scored, cells)
            except Exception as exc:
                self.code_failure(sid, exc, recovery)
                return None
            # The accepted rows follow the answer files, as in the legacy runner.
            for run in scored.runs.values():
                for row in run.stages:
                    self.journal.write(sid, row, recovery)
            if not failed:
                cells.rename(self.out / "derived" / sid)
        finally:
            # After a code error the staging folder goes; derived/<sid> stays absent.
            if cells.exists():
                shutil.rmtree(cells)
        runs = [scored.runs[dim] for dim in failed]
        return Outcome(
            answer=None if failed else scored.levels,
            failure=runs[0].failure if runs else None,
            recoverable=bool(runs) and all(run.recoverable for run in runs),
            budget={dim: scored.runs[dim].budget for dim in failed},
        )


def run_local(
    plan,
    run_name,
    transport_for,
    *,
    base_url_sha256,
    resume=False,
    max_workers=128,
    sleep=None,
    jitter=random.uniform,
):
    """Run the plan into <runs root>/<run_name>; return (exit code, text-free summary).

    ``transport_for(sid)`` gives the session's transport (the LiteLLM transport for a real
    run); ``base_url_sha256`` is the route receipt. The exit codes are engine_rerun_run's.
    """
    if type(max_workers) is not int or max_workers < 1:
        raise RerunRefusal("engine_rerun_max_workers_invalid")
    config = run_config(plan, dry_run=False, base_url_sha256=base_url_sha256)
    if not resume:
        # A new run refuses a changed runs root before it writes anything.
        sync_root(plan, write=False)
        outside_git(safe_path(plan.root)).mkdir(parents=True, exist_ok=True)
    out = open_run(plan, run_name, config, resume)
    sync_root(plan, write=True)
    with run_lock(out):
        journal = Journal(out / "calls.jsonl", config["backend"])
        if journal.path.exists():
            repair_tail(journal.path)
        latest = {(row["session"], row.get("dimension")): row for row in journal_rows(journal.path)}
        sessions = config["sessions"]
        pending = [
            sid
            for sid in sessions
            if not all(
                latest.get((sid, dim), {}).get("result") == "accepted"
                and answer_path(out, sid, dim, 1).is_file()
                and (out / "derived" / sid / f"{dim}.r1.json").is_file()
                for dim in DIMENSIONS
            )
        ]
        for sid in pending:
            for folder in (out / "answers" / sid, out / "derived" / sid, staging(out, sid)):
                if folder.exists():
                    shutil.rmtree(safe_path(folder))
        local = LocalRun(plan, out, config, transport_for, journal, sleep, jitter)
        results = local.run(pending, max_workers)
        code, counts = summary(local, sessions, pending, results, journal_rows(journal.path))
    return code, dict(run=run_name, **counts)

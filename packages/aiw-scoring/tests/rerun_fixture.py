"""A synthetic saved draft 11 run in the legacy layout, for the Description re-run tests.

Three invented sessions (two on task 1, one active session on task 2), invented packets,
facts, answers and derived cells. The saved Description answers come from the draft 11
prompt, so they hold no des_off_topic (L523). No real data.
"""

import importlib
import json
from pathlib import Path
from uuid import UUID

from draft7_fixture import empty
from evidence_corpus import finish
from test_engine_draft13 import RUBRIC, case_for

from aiw_scoring import engine_rerun_run
from aiw_scoring.engine_rerun_run import run_rerun
from aiw_scoring.engine_runner import Response
from aiw_scoring.evidence_context import chat_marker_acts
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.step_derive import derive
from aiw_scoring.step_prompts_v6 import study1_facts

SESSIONS = [str(UUID(int=n)) for n in (0xA1, 0xB2, 0xC3)]
SOURCE = "d11full-r1"
MODEL = "synthetic-judge"
CODE = dict(python="3.14.6", openssl="synthetic", git_head="0" * 40, src_sha256="1" * 64)
RUN = "d13des-r1"
ROUTE = "3" * 64


def save(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return digest(raw)


def save_json(path, value):
    # The legacy write_json layout: indent 2 and a final newline.
    return save(path, (json.dumps(value, indent=2) + "\n").encode())


def packet_text(sid):
    """Invented packet.md text; K1 compares only its bytes (non-ASCII on purpose)."""
    return f"# Synthetic packet {sid}\n\nInvented café line, marker zebra-quartz-{sid[-2:]}.\n"


def session_case(task):
    active = task == 2
    case = case_for("description", 9, active)
    case["facts"]["task"] = task
    case["facts"] = study1_facts(case["facts"])
    case = finish(case, "rerun", (), active)
    if active:
        # Real Study 1 lists are empty; an active saved context needs the L521 chat acts.
        case["context"]["mns_chat_acts"] = chat_marker_acts(case["packet"], case["facts"])
    for dim in DIMENSIONS:
        if dim != "description":
            case["answers"][dim] = empty(dim)
    if active:
        case["answers"]["diligence"]["dil_unshared_removals"] = []
    # The packet has a hand edit; the judge contract records it.
    case["answers"]["diligence"]["dil_hand_edits"] = [dict(act="R3", effect="neither", tie=None)]
    return case


def build(root, run=SOURCE):
    """Write a runs root with one saved source run; return (root, cases by session)."""
    root = Path(root)
    pins = dict(index=save(root / "index.csv", b"synthetic\n"), facts={}, effective_facts={})
    pins["packets"], tasks, contexts, cases = {}, {}, {}, {}
    for number, sid in enumerate(SESSIONS):
        task = 2 if number == 2 else 1
        case = cases[sid] = session_case(task)
        facts, context = case["facts"], case["context"]
        pins["facts"][str(task)] = save_json(
            root / "facts" / f"facts-sheet-v1-task{task}.json", facts
        )
        pins["effective_facts"][str(task)] = digest(json.dumps(facts, sort_keys=True).encode())
        folder = root / "packets" / sid
        pins["packets"][sid] = {
            "packet.md": save(folder / "packet.md", packet_text(sid).encode()),
            "facts-sheet.json": save_json(folder / "facts-sheet.json", facts),
        }
        tasks[sid], contexts[sid] = task, context
        for dim in DIMENSIONS:
            answer = case["answers"][dim]
            save_json(root / run / "answers" / sid / f"{dim}.r1.json", answer)
            derived = derive(dim, answer, facts, 2, 6, {**context, "session_id": sid})
            save_json(root / run / "derived" / sid / f"{dim}.r1.json", derived)
    config = dict(
        version=1,
        dimensions=list(DIMENSIONS),
        steps_version=6,
        ai_failure_rule="L356",
        ai_failure_context=contexts,
        final_count=2,
        model=MODEL,
        backend="litellm",
        reasoning_effort="high",
        repeats=1,
        sessions=SESSIONS,
        tasks=tasks,
        sha256=pins,
        scorer="draft_11",
        packet_ids={sid: context["packet_ids"] for sid, context in contexts.items()},
        code=CODE,
        base_url_sha256="2" * 64,
    )
    save_json(root / run / "config.json", config)
    return root, cases


def reply(answer):
    """A chat completions reply whose content is ``answer``."""
    content = json.dumps(answer)
    return Response(200, json.dumps({"choices": [{"message": {"content": content}}]}).encode())


class Judge:
    """A stub route: each session's saved answer plus des_off_topic, or HTTP 503 for a
    failing session; keeps each call's session and sent body bytes."""

    def __init__(self, cases, failing=()):
        self.cases, self.failing, self.calls, self.bodies = cases, set(failing), [], []

    def transport_for(self, sid):
        judge = self

        class Route:
            def send(self, body):
                judge.calls.append(sid)
                judge.bodies.append((sid, body))
                if sid in judge.failing:
                    return Response(503, b"{}")
                answer = dict(judge.cases[sid]["answers"]["description"], des_off_topic=[])
                return reply(answer)

        return Route()


def prepare(tmp_path, monkeypatch):
    """The saved source run under tmp_path; scripts/ importable; fixed provenance."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    # Provenance runs git; the receipt shape is the same with a fixed value.
    monkeypatch.setattr(engine_rerun_run, "provenance", lambda: dict(CODE))
    return build(tmp_path / "runs")


def real(plan, judge, name=RUN, **kwargs):
    kwargs.setdefault("sleep", lambda _s: None)
    return run_rerun(
        plan, name, judge.transport_for, dry_run=False, base_url_sha256=ROUTE, **kwargs
    )


def cli(argv, capsys):
    code = importlib.import_module("engine_rerun_description").main(argv)
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line[:1] == "{"]
    return code, lines


def args(root, *extra):
    return ["--runs-root", str(root), "--source-run", SOURCE, "--rubric", str(RUBRIC), *extra]


def rows(root, name=RUN):
    return [json.loads(line) for line in (root / name / "calls.jsonl").read_text().splitlines()]


def no_route(monkeypatch):
    """Fail on any credentials read, preflight, LiteLLM transport or urlopen."""
    script = importlib.import_module("engine_rerun_description")

    def refuse(*_args, **_kwargs):
        raise AssertionError("route touched")

    for name in ("credentials", "preflight", "LiteLLMTransport"):
        monkeypatch.setattr(script, name, refuse)
    monkeypatch.setattr("urllib.request.urlopen", refuse)

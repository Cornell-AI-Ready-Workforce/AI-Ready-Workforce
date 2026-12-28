"""Offline replay checks. No private files, credentials or gateway."""

import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from aiw_scoring import replay_gate_run as replay
from aiw_scoring.engine_rerun import RerunRefusal
from aiw_scoring.engine_runner import AttemptBudget
from aiw_scoring.hashes import digest
from aiw_scoring.replay_gate import ReplayGateRefusal
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.step_context_contract_v6 import StartRefusal


@pytest.fixture
def command(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    return importlib.import_module("replay_gate").main


def test_fixed_sample_takes_eighty_per_task_independent_of_input_order():
    sessions = [f"session-{n}" for n in range(190)]
    tasks = {s: 1 if n < 100 else 2 for n, s in enumerate(sessions)}
    selected = replay.fixed_sessions(dict(sessions=sessions, tasks=tasks))
    assert selected == replay.fixed_sessions(dict(sessions=sessions[::-1], tasks=tasks))
    assert len(selected) == 160
    assert sum(tasks[s] == 1 for s in selected) == 80


def write_baseline(baseline, pairs):
    baseline.mkdir()
    tables = ["a.csv", "b.csv", "c.csv"]
    limits = dict(
        changed_levels=0.1, largest_skill_shift=0.1, skill_shift=dict.fromkeys(DIMENSIONS, 0.1)
    )
    raw = json.dumps(dict(tables=tables, limits=limits))
    (baseline / "baseline.json").write_text(raw)
    for i, name in enumerate(tables):
        rows = [f"{s},{d},{4 if n == i else 3}" for n, (s, d) in enumerate(pairs)]
        (baseline / name).write_text("\n".join(["session_id,dimension,level", *rows]))


@pytest.fixture
def lab(tmp_path, monkeypatch):
    sessions = [f"synthetic-{n}" for n in range(12)]
    pairs = [(s, d) for s in sessions for d in DIMENSIONS]
    baseline = tmp_path / "baseline"
    write_baseline(baseline, pairs)
    _, _, hashes, settings = replay._baseline(baseline)
    meta = dict(
        model="synthetic-route",
        reasoning_effort="high",
        code={"git_head": "a"},
        tables=hashes,
        settings_sha256=settings,
    )
    spec = SimpleNamespace(base=None, specification={"revision": "draft_11"})
    plan = SimpleNamespace(
        spec=spec,
        facts={1: {}},
        tables=dict.fromkeys(sessions),
        config=dict(
            tasks=dict.fromkeys(sessions, 1),
            scorer="draft_11",
            ai_failure_context={s: {} for s in sessions},
        ),
    )
    state = SimpleNamespace(
        calls=[],
        fail=set(),
        level=3,
        meta=meta,
        out=tmp_path / "run",
        pairs=pairs,
        args=[
            "run",
            "--lab",
            str(tmp_path),
            "--baseline",
            str(baseline),
            "--out",
            str(tmp_path / "run"),
        ],
    )

    def judge(request, messages, schema, transport, **kwargs):
        assert request.reasoning_effort == "high" and request.model == "synthetic-route"
        state.calls.append(messages)
        if messages in state.fail:
            return SimpleNamespace(answer=None, recoverable=False, failure="invalid_answer")
        row = dict(
            dimension=request.dimension,
            result="accepted",
            nonce=uuid4().hex,
            headers={"x-litellm-model-id": "synthetic-deployment"},
        )
        kwargs["record"](row)
        return SimpleNamespace(answer=dict(level=state.level), stages=[row])

    monkeypatch.setattr(
        replay, "prepare", lambda *_: replay.Replay(plan, {p: p for p in pairs}, meta, tmp_path)
    )
    monkeypatch.setattr(replay, "transport", lambda *_: object())
    monkeypatch.setattr(replay, "run_dimension", judge)
    monkeypatch.setattr(
        replay, "derive_cell", lambda spec, dim, answer, *args: dict(**answer, lower_bound=False)
    )
    package = SimpleNamespace(schemas=dict.fromkeys(DIMENSIONS), wires={})
    monkeypatch.setattr(replay, "generate_prompts", lambda *_: package)
    return state


def test_resume_reuses_only_matching_accepted_cells_then_issues_receipt(command, lab, capsys):
    lab.fail = set(lab.pairs)
    assert command(lab.args) == 2
    assert len(lab.calls) == 4 and {dim for _, dim in lab.calls} == set(DIMENSIONS)
    lab.fail -= set(lab.calls)
    lab.fail = {next(iter(lab.fail))}
    lab.calls.clear()
    assert command(lab.args) == 2
    assert set(lab.calls) == set(lab.pairs)
    assert not (lab.out / "receipt.json").exists()
    lab.calls.clear()
    lab.meta["code"]["git_head"] = "b"
    assert command(lab.args) == 2
    assert "manifest" in capsys.readouterr().out and not lab.calls
    lab.meta["code"]["git_head"] = "a"
    lab.fail, failed = set(), lab.fail
    assert command(lab.args) == 0
    assert set(lab.calls) == failed
    assert json.loads((lab.out / "receipt.json").read_text())["verdict"] == "within limits"
    rows = (lab.out / "calls.jsonl").read_text().splitlines()
    assert len(rows) == len(lab.pairs)
    assert json.loads(rows[0])["headers"]["x-litellm-model-id"] == "synthetic-deployment"


def test_resume_after_accepted_journal_write_never_repeats_call(command, lab, monkeypatch):
    write = replay.Journal.write

    def interrupt(journal, session, row, recovery):
        write(journal, session, row, recovery)
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(replay, "WORKERS", 1)
        patch.setattr(replay.Journal, "write", interrupt)
        assert command(lab.args) == 2
    assert len(lab.calls) == 1
    assert command(lab.args) == 0
    assert sorted(lab.calls) == sorted(lab.pairs)


@pytest.mark.parametrize("damage", ["missing_answer", "copied_answer", "missing_journal", "failed"])
def test_resume_refuses_unmatched_evidence(command, lab, damage, capsys):
    assert command(lab.args) == 0
    receipt = lab.out / "receipt.json"
    receipt.unlink()
    journal = lab.out / "calls.jsonl"
    first, second, *_ = lab.out.glob("*.delegation.json")
    if damage == "missing_answer":
        first.unlink()
    elif damage == "copied_answer":
        first.write_bytes(second.read_bytes())
    elif damage == "missing_journal":
        journal.unlink()
    else:
        journal.write_text(journal.read_text().replace('"accepted"', '"failed"', 1))
    lab.calls.clear()
    assert command(lab.args) == 2
    assert "replay_gate_evidence_mismatch" in capsys.readouterr().out
    assert not lab.calls and not receipt.exists()


def test_outside_limits_exits_one_without_printing_sessions(command, lab, capsys):
    lab.level = 1
    assert command(lab.args) == 1
    assert "synthetic-0" not in capsys.readouterr().out
    receipt = json.loads((lab.out / "receipt.json").read_text())
    assert receipt["verdict"] == "outside limits"
    assert receipt["run"]["code"] == lab.meta["code"]
    lab.calls.clear()
    assert command(lab.args) == 2
    assert "replay_gate_already_finished" in capsys.readouterr().out and not lab.calls


def test_resume_refuses_a_saved_level_that_disagrees_with_the_answer(command, lab, capsys):
    lab.fail = {pair for pair in lab.pairs if pair[1] == "description"}
    assert command(lab.args) == 2
    saved = next(lab.out.glob("*.delegation.json"))
    saved.write_text(json.dumps(json.loads(saved.read_text()) | dict(level=1)))
    lab.calls.clear()
    lab.fail.clear()
    assert command(lab.args) == 2
    assert "saved_level_mismatch" in capsys.readouterr().out
    assert not lab.calls and not (lab.out / "receipt.json").exists()


def test_failure_limit_stops_pending_work(monkeypatch):
    calls = []
    monkeypatch.setattr(replay, "WORKERS", 1)
    with pytest.raises(ReplayGateRefusal, match="failure_limit"):
        replay.run_batch(range(40), lambda pair: calls.append(pair), replay.RunControl())
    assert len(calls) == 20


@pytest.fixture(scope="module")
def archive(tmp_path_factory):
    root = tmp_path_factory.mktemp("archive")
    paths = dict(
        source_run="primary/first",
        additional_run="other/second",
        official_run="published/original",
        reliability_run="repeats",
        routing_run="gateway",
        credentials_dir="local",
    )
    for folder in paths.values():
        (root / folder).mkdir(parents=True)
    sessions = [str(UUID(int=n)) for n in range(466)]
    tasks = {s: 1 + n % 2 for n, s in enumerate(sessions)}
    (root / "primary/sessions.txt").write_text("\n".join(sessions))
    hashes = {}
    for session in sessions:
        folder = root / "primary/packets" / session
        folder.mkdir(parents=True)
        (folder / "packet.md").write_text(session)
        hashes[session] = {
            dim: digest(json.dumps([session, dim, "official", "high", ""]).encode())
            for dim in DIMENSIONS
        }

    def save(path, value):
        raw = json.dumps(value).encode()
        (root / path).write_bytes(raw)
        return digest(raw)

    config = dict(
        model="official",
        reasoning_effort="high",
        tasks=tasks,
        sessions=sessions,
        kept_requests={
            s: {d: dict(sha256=h) for d, h in hashes[s].items() if d != "discernment"}
            for s in sessions
        },
        sha256=dict(discernment_requests={s: hashes[s]["discernment"] for s in sessions}),
        ai_failure_context={},
        rubric={},
        scorer="draft_11",
    )
    source = save("published/original/config.json", config)
    gateway = digest(b"https://example.invalid")
    save(
        "repeats/manifest.json",
        dict(source=source, models=dict(hydrogen="route"), gateway=gateway, effort="high"),
    )
    save(
        "gateway/config.json",
        dict(
            model="route", base_url_sha256=gateway, reasoning_effort="high", sha256=config["sha256"]
        ),
    )
    rows = [f"{s},{dim},3" for s in sessions for dim in DIMENSIONS]
    raw = "\n".join(["session_id,dimension,level", *rows]).encode()
    (root / "published/official_levels.csv").write_bytes(raw)
    save("published/official_levels.csv.receipt.json", dict(sha256=digest(raw)))
    selected = sorted(replay.fixed_sessions(config))
    for name, sample in [("baseline", selected), ("different", sessions[:160])]:
        write_baseline(root / name, [(s, dim) for s in sample for dim in DIMENSIONS])
        save(f"{name}/replay-paths.json", paths)
    return root, config


@pytest.mark.parametrize(
    "damage, expected",
    [
        (None, "640 requests for 160 sessions"),
        ("description", "replay_gate_request_hash_mismatch"),
        ("discernment", "replay_gate_second_request_hash_mismatch"),
        ("sample", "replay_gate_baseline_sample_mismatch"),
    ],
)
def test_check_verifies_archive_before_credentials(
    command, archive, monkeypatch, capsys, damage, expected
):
    root, config = archive
    baseline = root / ("different" if damage == "sample" else "baseline")
    # Hashes cover the full archive, including requests outside the paid sample.
    selected = replay.fixed_sessions(config)
    target = next(s for s in reversed(config["sessions"]) if s not in selected)

    def plan_sources(folder, name, rubric, *, additional, **kwargs):
        assert folder / name == root / "primary/first"
        assert additional == [root / "other/second/config.json"]
        return SimpleNamespace(
            config=config, spec=SimpleNamespace(sha256="test"), facts={1: {}, 2: {}}
        )

    def build(spec, dim, messages, *, facts, model, reasoning_effort, nonce):
        if dim == damage and messages == target:
            messages = "changed"
        return [messages, dim, model, reasoning_effort, nonce]

    monkeypatch.setattr(replay, "plan_sources", plan_sources)
    monkeypatch.setattr(replay, "build_messages", lambda spec, dim, facts, packet: packet)
    monkeypatch.setattr(replay, "build_request", build)
    monkeypatch.setattr(replay, "credentials", lambda *_: pytest.fail("read credentials"))
    code = command(["run", "--lab", str(root), "--baseline", str(baseline), "--check"])
    output = capsys.readouterr().out
    assert code == (2 if damage else 0)
    assert expected in output and target not in output


@pytest.mark.parametrize("path", [None, "/absolute", "../outside"])
def test_missing_or_unsafe_lab_paths_are_refused(command, tmp_path, capsys, path, archive):
    if path is not None:
        root, _ = archive
        paths = json.loads((root / "baseline/replay-paths.json").read_bytes())
        (tmp_path / "replay-paths.json").write_text(json.dumps(paths | dict(source_run=path)))
    assert command(["run", "--lab", "lab", "--baseline", str(tmp_path), "--check"]) == 2
    code = "replay_gate_paths_missing" if path is None else "replay_gate_paths_invalid"
    assert code in capsys.readouterr().out


@pytest.mark.parametrize("override", [None, *replay.ENV_NAMES])
def test_transport_refuses_changed_gateway_or_environment(tmp_path, monkeypatch, override):
    for name in replay.ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    if override:
        monkeypatch.setenv(override, "synthetic")
    monkeypatch.setattr(replay, "preflight", lambda *_: pytest.fail("contacted gateway"))
    (tmp_path / ".env").write_text(
        "AIW_LAB_LITELLM_BASE_URL=https://example.invalid\nAIW_LAB_LITELLM_API_KEY=test\n"
    )
    code = "replay_gate_lab_environment_override" if override else "replay_gate_gateway_mismatch"
    with pytest.raises(ReplayGateRefusal, match=code):
        replay.transport(tmp_path, dict(model="route", gateway=digest(b"https://other.invalid")))


@pytest.mark.parametrize(
    "error, expected",
    [
        (
            StartRefusal("preflight_failed: model_not_listed"),
            dict(refusal="preflight_failed: model_not_listed"),
        ),
        (
            RerunRefusal("engine_rerun_source_cell_missing", session="synthetic"),
            dict(refusal="engine_rerun_source_cell_missing"),
        ),
        (ValueError("private input"), dict(refusal="replay_gate_run_failed", error="ValueError")),
    ],
)
def test_command_prints_safe_refusals_only(command, monkeypatch, capsys, error, expected):
    def refuse(*args):
        raise error

    monkeypatch.setattr(replay, "prepare", refuse)
    assert command(["run", "--lab", "lab", "--baseline", "baseline", "--check"]) == 2
    assert json.loads(capsys.readouterr().out) == expected


def test_recovery_shares_the_original_budget(command, lab, monkeypatch):
    judge = replay.run_dimension
    budget = AttemptBudget(calls=2)
    seen = []

    def recover(request, messages, schema, transport, **kwargs):
        if messages == lab.pairs[0]:
            seen.append(kwargs["budget"])
            if len(seen) == 1:
                return SimpleNamespace(answer=None, recoverable=True, budget=budget)
        return judge(request, messages, schema, transport, **kwargs)

    monkeypatch.setattr(replay, "run_dimension", recover)
    assert command(lab.args) == 0
    assert len(seen) == 2 and seen[0] is None and seen[1] is budget
    rows = [json.loads(line) for line in (lab.out / "calls.jsonl").read_text().splitlines()]
    assert sum(bool(row.get("recovery")) for row in rows) == 1


def test_changed_baseline_prevents_receipt(command, lab, capsys):
    settings = lab.out.parent / "baseline/baseline.json"
    settings.write_text(settings.read_text() + "\n")
    assert command(lab.args) == 2
    assert "replay_gate_baseline_changed" in capsys.readouterr().out
    assert not (lab.out / "receipt.json").exists()


def test_progress_counts_completed_cells_without_session_ids(monkeypatch, capsys):
    monkeypatch.setattr(replay, "WORKERS", 1)
    control = replay.RunControl()
    pilot = replay.run_batch(range(4), lambda n: True, control)
    with pytest.raises(ReplayGateRefusal, match="incomplete"):
        replay.run_batch(range(4, 200), lambda n: n not in (10, 150), control, pilot)
    assert capsys.readouterr().out.splitlines() == [
        "Completed 100 cells (99 accepted, 1 failed).",
        "Completed 200 cells (198 accepted, 2 failed).",
    ]

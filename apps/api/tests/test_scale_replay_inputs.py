"""Replay workload identity and local gate configuration, without PostgreSQL."""
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from scripts.scale_replay_inputs import DEFAULT_DISTRIBUTION, prepare_arrivals


@pytest.fixture
def scale_port(monkeypatch):
    from scripts import scale_gate

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def bind(self, address):
            pass

        def getsockname(self):
            return "127.0.0.1", 56439

    monkeypatch.setattr(scale_gate.socket, "socket", Socket)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")


def test_arrival_replay_is_stable_across_fresh_seed_manifests(tmp_path):
    paths = [tmp_path / name for name in ("a.json", "b.json")]
    for index, path in enumerate(paths):
        path.write_text(json.dumps([{"tenant_id": "scale-0", "study_entry": {
            "participant_id": f"random-{index}", "assignment_id": f"assignment-{index}",
            "org_slug": "scale-0", "project_id": "scale"}}]))
        prepare_arrivals(path, seed=406)
    assert paths[0].read_text() == paths[1].read_text()
    before = paths[1].read_text()
    prepare_arrivals(paths[1], seed=407)
    assert paths[1].read_text() != before


def test_replay_target_resolves_from_a_tenant_scoped_arrival_without_session_randomness(monkeypatch):
    from contextlib import contextmanager
    from scripts.scale_replay_inputs import resolve_target
    from app.db import router
    statements = []
    row = SimpleNamespace(launch_metadata={"external_ref": {"participant_id": "synthetic-arrival"}}, attempt_index=1)

    def execute(statement):
        statements.append(statement)
        return SimpleNamespace(one=lambda: row)

    @contextmanager
    def database():
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(router, "get_session_for_current_tenant", database)
    for target in ("random-session-a", "random-session-b"):
        job = SimpleNamespace(tenant_id="scale-0", target_id=target)
        assert resolve_target(job) == "scale-0:synthetic-arrival:task-1"
        assert set(statements[-1].compile().params.values()) == {"scale-0", target}
    row.launch_metadata = {}
    with pytest.raises(RuntimeError, match="scale_replay_target_missing"):
        resolve_target(job)


def test_distribution_options_keep_defaults_and_allow_separate_judge_and_card_values():
    import argparse
    from scripts.scale_replay_inputs import add_delay_options, delay_distributions
    parser = argparse.ArgumentParser()
    add_delay_options(parser)
    assert delay_distributions(parser.parse_args([])) == {
        kind: DEFAULT_DISTRIBUTION for kind in ("judge", "card", "worker")}
    args = parser.parse_args(["--judge-delay-median-seconds", "1", "--card-delay-cap-seconds", "10"])
    distributions = delay_distributions(args)
    assert distributions["judge"]["median"] == 1
    assert distributions["card"]["cap"] == 10
    args.card_delay_median_seconds = float("nan")
    with pytest.raises(ValueError):
        delay_distributions(args)


def test_workload_contract_covers_authored_inputs_and_excludes_output_paths(tmp_path):
    from scripts.scale_replay_inputs import workload_contract
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("{}")
    material = tmp_path / "source.txt"
    material.write_text("a")
    args = SimpleNamespace(family_manifest=manifest, sessions=2000, tenants=2, random_seed=406, participants=200,
                           active_seconds=300, api_containers=3, worker_containers=2, output="a")
    before = workload_contract(args)
    args.output = "b"
    assert workload_contract(args) == before
    material.write_text("b")
    assert workload_contract(args) != before


@pytest.mark.parametrize("relative", [".DS_Store", ".cache/metadata", "visible/.cache/metadata"])
def test_manifest_tree_hash_skips_hidden_files_and_directories(tmp_path, relative):
    from scripts.scale_replay_inputs import workload_contract
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("{}")
    args = SimpleNamespace(family_manifest=manifest, sessions=2000, tenants=2, random_seed=406, participants=200,
                           active_seconds=300, api_containers=3, worker_containers=2)
    before = workload_contract(args)
    hidden = tmp_path / relative
    hidden.parent.mkdir(parents=True, exist_ok=True)
    hidden.write_text("ignored metadata")
    assert workload_contract(args) == before


@pytest.mark.parametrize("relative,field", [
    ("apps/api/scripts/workspace_load.py", "driver_sha256"),
    ("apps/api/scripts/scale_workload.py", "scale_workload_sha256"),
    ("apps/api/scripts/scale_artifacts.py", "scale_artifacts_sha256"),
    ("apps/api/scripts/scale_latency.py", "scale_latency_sha256"),
    ("apps/api/scripts/scale_post_submit.py", "scale_post_submit_sha256"),
    ("deploy/scale/compose.yml", "compose_sha256"),
])
def test_workload_contract_hashes_every_workload_source(tmp_path, monkeypatch, relative, field):
    from scripts import scale_replay_inputs
    for name in ("apps/api/scripts/workspace_load.py", "apps/api/scripts/scale_workload.py",
                 "apps/api/scripts/scale_artifacts.py", "apps/api/scripts/scale_latency.py",
                 "apps/api/scripts/scale_post_submit.py", "deploy/scale/compose.yml"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    manifest = tmp_path / "pack/manifest.yaml"
    manifest.parent.mkdir()
    manifest.write_text("{}")
    monkeypatch.setattr(scale_replay_inputs, "SCRIPTS", tmp_path / "apps/api/scripts")
    monkeypatch.setattr(scale_replay_inputs, "ROOT", tmp_path)
    args = SimpleNamespace(family_manifest=manifest, sessions=2000, tenants=2, random_seed=406, participants=200,
                           active_seconds=300, api_containers=3, worker_containers=2)
    before = scale_replay_inputs.workload_contract(args)
    (tmp_path / relative).write_text("changed workload")
    after = scale_replay_inputs.workload_contract(args)
    assert after[field] != before[field]
    assert {key for key in before if before[key] != after[key]} == {field}


@pytest.mark.parametrize("status", ["", " M apps/api/scripts/scale_worker.py\n", "?? new-file\n"])
def test_load_identity_records_revision_and_dirty_status(monkeypatch, status):
    from scripts import scale_gate
    commands = []

    def check_output(command, *, cwd, text):
        commands.append(command)
        assert cwd == scale_gate.ROOT and text
        return "a" * 40 + "\n" if command == ["git", "rev-parse", "HEAD"] else status

    monkeypatch.setattr(scale_gate.subprocess, "check_output", check_output)
    assert scale_gate.load_identity() == {"revision": "a" * 40, "dirty": bool(status)}
    assert commands == [["git", "rev-parse", "HEAD"], ["git", "status", "--porcelain"]]


@pytest.mark.parametrize("mode,dirty", [("load", False), ("load", True), ("plans", None)])
def test_seeder_receives_only_revision_from_the_added_compose_variables(tmp_path, monkeypatch, scale_port, mode, dirty):
    from scripts import scale_gate
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("{}")
    captured, git_commands = [], []

    def run(command, **kwargs):
        if command[-3:] == ["config", "--images", "postgres"]:
            assert mode == "load"
            return subprocess.CompletedProcess(command, 0, stdout="postgres:test-image\n")
        if "pg_isready" in command:
            assert mode == "load"
        if "apps/api/scripts/seed_scale.py" in command:
            captured.append(kwargs["env"])
            if mode == "load":
                # Keep the final report writer active while stopping before any seed or container work.
                (tmp_path / "output/load.json").write_text(json.dumps({
                    "passed": True, "failures": [], "request_routes": {}, "p95_budgets_ms": {},
                }))
            raise RuntimeError("stop after seed environment capture")
        return subprocess.CompletedProcess(command, 0)

    def load_identity():
        assert mode == "load", "plans mode must not read or record load identity"
        return dict(revision="a" * 40, dirty=dirty)

    def check_output(command, *, cwd, text):
        git_commands.append(command)
        assert command == ["git", "rev-parse", "HEAD"]
        assert cwd == scale_gate.ROOT and text
        return "a" * 40 + "\n"

    monkeypatch.setattr(scale_gate, "load_identity", load_identity)
    monkeypatch.setattr(scale_gate.subprocess, "check_output", check_output)
    monkeypatch.setattr(scale_gate, "run", run)
    monkeypatch.setattr(scale_gate.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(
        command, 0, stdout=""))
    monkeypatch.setenv("AIW_SCALE_SEED", "from-shell")
    monkeypatch.setenv("AIW_SCALE_DB_PORT", "0")
    monkeypatch.setenv("AIW_GIT_SHA", "old-shell-revision")
    for kind in ("WORKER", "JUDGE", "CARD"):
        for name in DEFAULT_DISTRIBUTION:
            monkeypatch.delenv(f"AIW_SCALE_{kind}_DELAY_{name.upper()}", raising=False)
    monkeypatch.setattr(sys, "argv", ["scale_gate", mode, "--family-manifest", str(manifest),
                                      "--output", str(tmp_path / "output")])
    with pytest.raises(RuntimeError, match="stop after seed environment capture"):
        scale_gate.main()
    [environment] = captured
    assert environment["AIW_GIT_SHA"] == "a" * 40
    assert environment["AIW_SCALE_SEED"] == "from-shell"
    assert not any(key.startswith("AIW_SCALE_") and "_DELAY_" in key for key in environment)
    assert "AIW_SCALE_OWNER_URL" in environment
    if mode == "load":
        saved = json.loads((tmp_path / "output/load.json").read_text())["worker_model_assumptions"]
        assert saved["revision"] == "a" * 40 and saved["dirty"] is dirty
        assert git_commands == []
    else:
        assert git_commands == [["git", "rev-parse", "HEAD"]]
        assert not (tmp_path / "output/load.json").exists()


def test_plans_replay_receives_measured_revision_after_seeding(tmp_path, monkeypatch, scale_port):
    from scripts import scale_gate
    environments = []

    def run(command, **kwargs):
        if "apps/api/scripts/seed_scale.py" in command:
            (tmp_path / "runtime-password").write_text("synthetic")
        if "pytest" in command:
            environments.append(kwargs["env"])
            (tmp_path / "plans.json").write_text('{"passed": true}')
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(scale_gate, "run", run)
    monkeypatch.setattr(scale_gate, "git_revision", lambda: "a" * 40)
    monkeypatch.setattr(scale_gate.subprocess, "run", lambda command, **kwargs: subprocess.CompletedProcess(
        command, 0, stdout=""))
    monkeypatch.setenv("AIW_GIT_SHA", "old-shell-revision")
    monkeypatch.setenv("AIW_SCALE_DB_PORT", "0")
    monkeypatch.setattr(sys, "argv", ["scale_gate", "plans", "--family-manifest", "unused.yaml",
                                      "--output", str(tmp_path)])
    scale_gate.main()
    assert environments[0]["AIW_GIT_SHA"] == "a" * 40
    assert not (tmp_path / "runtime-password").exists()

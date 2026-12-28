from __future__ import annotations

from http.client import IncompleteRead
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
from urllib import request
from urllib.error import URLError

import pytest
import yaml

from scripts.plan_ci import main as plan_main, plan_tests
from scripts.release_gate_sha import release_gate_sha


ROOT = Path(__file__).resolve().parents[3]


def test_checkout_aborts_stalled_fetches_and_fails_closed():
    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    checkouts = [(job, step) for job in workflow["jobs"].values() for step in job["steps"]
                 if step.get("uses", "").startswith("actions/checkout@")]
    assert checkouts
    for job, checkout in checkouts:
        env = workflow.get("env", {}) | job.get("env", {}) | checkout.get("env", {})
        assert int(env["GIT_HTTP_LOW_SPEED_LIMIT"]) > 0
        assert 0 < int(env["GIT_HTTP_LOW_SPEED_TIME"]) <= 30
        assert not checkout.get("continue-on-error")
        assert not job.get("continue-on-error")


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def commit(repo: Path, path: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", path)
    return git(repo, "rev-parse", "HEAD")


def run(sha: str, **fields) -> dict:
    return {"head_sha": sha, "head_branch": "main", "event": "push",
            "status": "completed", "conclusion": "success", **fields}


@pytest.fixture
def main_history(tmp_path, monkeypatch):
    git(tmp_path, "init", "-qb", "main")
    git(tmp_path, "config", "user.name", "CI test")
    git(tmp_path, "config", "user.email", "ci@example.invalid")
    git(tmp_path, "config", "commit.gpgsign", "false")
    base = commit(tmp_path, "application.py")
    pages = [[run(base)]]
    calls = []

    def urlopen(req, *, timeout):
        calls.append(req)
        assert req.get_header("Authorization") == "Bearer test-github-token"
        assert timeout == 10
        assert req.full_url.startswith("https://api.github.com/repos/test/repo/actions/workflows/api-ci.yml/runs?")
        assert "branch=main" in req.full_url and "event=push" in req.full_url
        assert "status=success" in req.full_url and "per_page=100" in req.full_url
        page = int(req.full_url.rsplit("page=", 1)[1])
        return BytesIO(json.dumps({"workflow_runs": pages[min(page - 1, len(pages) - 1)]}).encode())

    monkeypatch.setenv("GITHUB_TOKEN", "test-github-token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "test/repo")
    monkeypatch.setattr(request, "urlopen", urlopen)
    return tmp_path, base, pages, calls


@pytest.mark.parametrize(("paths", "platform", "frontend"), [
    (["spec.md"], False, "skip"),
    (["architecture/jobs.md"], False, "skip"),
    (["packages/aiw-scoring/docs/lessons.md"], False, "skip"),
    (["CHANGELOG.md", ".release-please-manifest.json"], False, "skip"),
    (["apps/app/components/example.tsx"], True, "full"),
    (["apps/api/app/services/jobs.py"], True, "skip"),
    (["apps/api/app/services/jobs.py", "apps/app/components/example.tsx"], True, "full"),
    (["README.md"], True, "full"),
    (["architecture/frontend-and-deployment.md"], True, "skip"),
    (["deploy/aws/README.md"], True, "skip"),
    (["deploy/aws/terraform/staging/README.md"], True, "skip"),
])
def test_main_push_uses_pr_scope(main_history, paths, platform, frontend):
    repo, base, _pages, calls = main_history
    for path in paths:
        commit(repo, path)
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": base}, repo)
    pr = plan_tests("pull_request", {"pull_request": {"base": {"ref": "main", "sha": base}}}, repo)
    assert plan["platform"] is platform
    assert plan["frontend_mode"] == frontend
    assert plan["platform"] == pr["platform"] and plan["frontend_mode"] == pr["frontend_mode"]
    assert plan["tenancy"] == pr["tenancy"]
    assert base in plan["reason"]
    assert calls


@pytest.mark.parametrize("release_merge", [False, True], ids=["docs-after-code", "release-merge-after-code"])
def test_cancelled_code_push_is_included_in_next_head_plan(main_history, release_merge):
    repo, base, pages, _calls = main_history
    code = commit(repo, "apps/api/app/services/jobs.py")
    if release_merge:
        git(repo, "checkout", "-qb", "release")
        commit(repo, "CHANGELOG.md")
        git(repo, "checkout", "main")
        git(repo, "merge", "--no-ff", "release", "-m", "release merge")
    else:
        commit(repo, "spec.md")
    head = git(repo, "rev-parse", "HEAD")
    pages[0] = [run(code, conclusion="cancelled"), run(base)]
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": code}, repo)
    assert plan["platform"] is True
    assert plan["frontend_mode"] == "skip"
    assert plan["tenancy"] is True
    assert base in plan["reason"]
    if release_merge:
        assert release_gate_sha(head, repo)["gate_sha"] == head


def test_base_is_newest_green_ancestor_not_latest_rerun(main_history):
    repo, base, pages, _calls = main_history
    newer = commit(repo, "apps/api/app/services/jobs.py")
    head = commit(repo, "spec.md")
    pages[0] = [run(base), run(head), run("f" * 40), run(newer)]
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": newer}, repo)
    assert plan["platform"] is False
    assert newer in plan["reason"]


def test_green_parent_release_merge_skips_metadata_and_gates_on_merge(main_history):
    repo, base, pages, _calls = main_history
    git(repo, "checkout", "-qb", "release")
    commit(repo, "CHANGELOG.md")
    commit(repo, ".release-please-manifest.json")
    git(repo, "checkout", "main")
    parent = commit(repo, "apps/api/app/services/jobs.py")
    git(repo, "merge", "--no-ff", "release", "-m", "release-please merge")
    head = git(repo, "rev-parse", "HEAD")
    pages[0] = [run(parent), run(base)]
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": parent}, repo)
    assert plan["platform"] is False
    assert plan["frontend_mode"] == "skip"
    assert plan["base_sha"] == parent
    assert "release metadata only" in plan["reason"]
    assert release_gate_sha(head, repo)["gate_sha"] == head


@pytest.mark.parametrize("invalid_fields", [
    {"event": "pull_request"}, {"event": "workflow_dispatch"}, {"head_branch": "feature"},
    {"conclusion": "cancelled"}, {"status": "in_progress"},
])
def test_only_completed_successful_main_pushes_are_bases(main_history, invalid_fields):
    repo, base, pages, _calls = main_history
    code = commit(repo, "apps/api/app/services/jobs.py")
    commit(repo, "spec.md")
    pages[0] = [run(code, **invalid_fields), run(base)]
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": code}, repo)
    assert plan["platform"] is True
    assert base in plan["reason"]


@pytest.mark.parametrize("failure", ["no-green", "api", "truncated", "zeros", "force-push", "bounded", "manual"])
def test_unproven_main_base_runs_full_with_reason(main_history, monkeypatch, failure):
    repo, base, pages, calls = main_history
    if failure == "force-push":
        git(repo, "checkout", "-qb", "old-main")
        before = commit(repo, "old-code.py")
        git(repo, "checkout", "main")
    else:
        before = "0" * 40 if failure == "zeros" else base
    commit(repo, "spec.md")
    if failure == "no-green":
        pages[0] = [run("f" * 40)]
    if failure == "bounded":
        pages[0] = [run("f" * 40)] * 100
    if failure in {"api", "truncated"}:
        class TruncatedResponse(BytesIO):
            def read(self, *args):
                raise IncompleteRead(b'{"workflow_runs":')

        def unavailable(*args, **kwargs):
            if failure == "truncated":
                return TruncatedResponse()
            raise URLError("unavailable")
        monkeypatch.setattr(request, "urlopen", unavailable)
    event_name = "workflow_dispatch" if failure == "manual" else "push"
    plan = plan_tests(event_name, {"ref": "refs/heads/main", "before": before}, repo)
    assert plan["platform"] is True
    assert plan["frontend_mode"] == "full"
    assert plan["tenancy"] is True
    expected = {"no-green": "no successful main push ancestor in run history", "api": "run history",
                "truncated": "run history unavailable (IncompleteRead)", "zeros": "zero",
                "force-push": "ancestor", "bounded": "bounded run history (500 runs)",
                "manual": "workflow_dispatch"}
    assert expected[failure] in plan["reason"]
    if failure == "bounded":
        assert len(calls) == 5
    if failure in {"zeros", "force-push", "manual"}:
        assert not calls


def test_run_history_pagination_reaches_green_ancestor(main_history):
    repo, base, pages, calls = main_history
    commit(repo, "spec.md")
    pages[:] = [[run("f" * 40)] * 100, [run(base)]]
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": base}, repo)
    assert plan["platform"] is False
    assert base in plan["reason"]
    assert len(calls) == 2


def test_run_history_stops_at_the_first_page_with_a_green_ancestor(main_history):
    repo, base, pages, calls = main_history
    commit(repo, "spec.md")
    pages[:] = [[run(base), *[run("f" * 40)] * 99], [run("e" * 40)] * 100]
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": base}, repo)
    assert plan["platform"] is False
    assert plan["base_sha"] == base
    assert len(calls) == 1


def test_planned_skips_reach_successful_final_gate(main_history, tmp_path):
    repo, base, _pages, _calls = main_history
    commit(repo, "spec.md")
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": base}, repo)
    jobs = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())["jobs"]
    gate = jobs["ci"]
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == set(jobs) - {"ci"}
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
           "PLAN_RESULT": "success", "CHECKS_RESULT": "success", "RUN_PLATFORM": str(plan["platform"]).lower(),
           "FRONTEND_MODE": plan["frontend_mode"], "RUN_TENANCY": str(plan["tenancy"]).lower()}
    assert jobs["workflow-checks"]["needs"] == "plan" and "if" not in jobs["workflow-checks"]
    for name in set(jobs) - {"ci", "plan", "workflow-checks"}:
        assert jobs[name]["needs"] == "plan"
        assert "needs.plan.outputs.platform == 'true'" in jobs[name]["if"]
        env[name.upper().replace("-", "_") + "_RESULT"] = "skipped"
    step = next(step for step in gate["steps"] if step.get("name") == "Require every planned check")
    result = subprocess.run(["bash", "-c", step["run"]], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", ["api-ci", "secret-scan"])
def test_only_main_push_concurrency_changes(name):
    workflow = yaml.safe_load((ROOT / f".github/workflows/{name}.yml").read_text())
    assert workflow["concurrency"] == {
        "group": name + "-${{ github.event_name != 'push' && github.ref == 'refs/heads/main' && github.sha || github.ref }}",
        "cancel-in-progress": True,
    }
    assert workflow["permissions"] == {"contents": "read"}
    if name == "api-ci":
        planner = workflow["jobs"]["plan"]
        assert planner["permissions"] == {"contents": "read", "actions": "read"}
        step = next(step for step in planner["steps"] if step.get("id") == "plan")
        assert step["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
        assert planner["steps"][0]["with"]["fetch-depth"] == 0
        assert all("permissions" not in job for key, job in workflow["jobs"].items() if key != "plan")


def size_gate():
    workflow = yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text())
    steps = workflow["jobs"]["workflow-checks"]["steps"]
    assert workflow["jobs"]["workflow-checks"]["needs"] == "plan"
    assert workflow["jobs"]["plan"]["outputs"]["base_sha"] == "${{ steps.plan.outputs.base_sha }}"
    step = next(step for step in steps if step.get("name") == "File size gate")
    assert step["env"]["BASE"] == (
        "${{ github.event_name == 'push' && github.ref == 'refs/heads/main' && "
        "(needs.plan.outputs.base_sha || 'HEAD^') || github.event.pull_request.base.sha || "
        "github.event.merge_group.base_sha || github.event.before }}"
    )
    return step["run"]


@pytest.fixture
def size_history(main_history):
    repo, _base, pages, calls = main_history
    target = repo / "apps/api/scripts/check_file_size.py"
    target.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "apps/api/scripts/check_file_size.py", target)
    (repo / "legacy.py").write_text("x" * 30_000)
    (target.parent / "file_size_baseline.json").write_text(json.dumps({"legacy.py": 30_000}))
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "size baseline")
    base = git(repo, "rev-parse", "HEAD")
    pages[0] = [run(base)]
    return repo, base, pages, calls


def test_cancelled_push_cannot_raise_file_size_allowance(size_history, monkeypatch):
    repo, base, pages, _calls = size_history
    (repo / "legacy.py").write_text("x" * 33_000)
    (repo / "apps/api/scripts/file_size_baseline.json").write_text(json.dumps({"legacy.py": 33_000}))
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "unverified allowance raise")
    before = git(repo, "rev-parse", "HEAD")
    commit(repo, "spec.md")
    pages[0] = [run(before, conclusion="cancelled"), run(base)]
    event_path, output = repo / "event.json", repo / "github-output"
    event_path.write_text(json.dumps({"ref": "refs/heads/main", "before": before}))
    monkeypatch.chdir(repo)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event_path))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert plan_main() == 0
    plan = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert plan["base_sha"] == base
    for gate_base, passes in ((before, True), (plan["base_sha"], False)):
        result = subprocess.run(
            ["bash", "-e", "-c", size_gate()], cwd=repo,
            env={**os.environ, "BASE": gate_base}, capture_output=True, text=True,
        )
        assert (result.returncode == 0) is passes, result.stderr
        if not passes:
            assert "exceeds its baseline of 30000 bytes" in result.stderr


@pytest.mark.parametrize(
    ("case", "violation"),
    [
        ("raised-parent", "legacy.py: 33000 bytes (~8250 tokens) exceeds its baseline of 30000 bytes"),
        ("root", None),
        ("root-growth", "legacy.py: 33000 bytes (~8250 tokens) exceeds its baseline of 30000 bytes"),
        ("root-unlisted", "new.py: 20001 bytes (~5000 tokens) exceeds the cap of 20000 bytes"),
        ("root-no-baseline", "legacy.py: 30000 bytes (~7500 tokens) exceeds the cap of 20000 bytes"),
    ],
)
def test_unproven_size_base_checks_first_parent_or_root(size_history, case, violation):
    repo, _base, _pages, _calls = size_history
    if case == "raised-parent":
        (repo / "legacy.py").write_text("x" * 33_000)
        (repo / "apps/api/scripts/file_size_baseline.json").write_text(json.dumps({"legacy.py": 33_000}))
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "unverified allowance raise")
    else:
        git(repo, "checkout", "--orphan", "new-root")
        if case == "root-no-baseline":
            git(repo, "rm", "-f", "apps/api/scripts/file_size_baseline.json")
        elif case == "root-growth":
            (repo / "legacy.py").write_text("x" * 33_000)
        elif case == "root-unlisted":
            (repo / "new.py").write_text("x" * 20_001)
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "root")
    plan = plan_tests("push", {"ref": "refs/heads/main", "before": "0" * 40}, repo)
    assert plan["platform"] is True and not plan.get("base_sha")
    result = subprocess.run(
        ["bash", "-e", "-c", size_gate()], cwd=repo,
        env={**os.environ, "BASE": plan.get("base_sha") or "HEAD^"}, capture_output=True, text=True,
    )
    assert result.returncode == (1 if violation else 0), result.stderr
    if violation:
        assert violation in result.stderr

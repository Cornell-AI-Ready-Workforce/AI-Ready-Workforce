from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
import shlex
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/api/scripts"))

import prepush
from prepush_ci import CI_ONLY
from test_prepush import checkout as checkout


JOBS = {"plan", "workflow-checks", "backend-checks", "frontend-build", "frontend-checks", "backend-tests",
        "scoring-tests", "release-checks", "release-smoke", "ci"}
LANE_JOBS = {"frontend-build": "frontend", "frontend-checks": "frontend", "backend-tests": "backend",
             "scoring-tests": "scoring", "release-checks": "tenancy", "backend-checks": "light"}


def comparable_env(env, lane):
    infrastructure = {"AIW_DATABASE_URL", "AIW_DATABASE_OWNER_URL", "AIW_RUNTIME_ROLE", "AIW_RUNTIME_PASSWORD",
                      "AIW_TEST_ADMIN_URL", "AIW_TENANCY_TEST_ADMIN_URL"} if lane in {"backend", "scoring", "tenancy"} else set()
    return {name: str(value) for name, value in env.items() if name not in infrastructure}


def assignments(command):
    words = shlex.split(command)
    end = words.index("uv") if "uv" in words else len(words)
    return dict(word.split("=", 1) for word in words[:end] if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word))


def normalize(command):
    words = shlex.split(re.sub(r"\$\{\{\s*matrix\.[^}]+\}\}", "MATRIX", command))
    prefix = words.index("uv") if "uv" in words else 0
    is_pytest = re.match(r"^(?:uv run (?:--extra dev )?)?(?:python -m )?pytest(?: |$)", shlex.join(words[prefix:]))
    words = [word for index, word in enumerate(words)
             if index >= prefix or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word) is None]
    result = []
    index = 0
    while index < len(words):
        word = words[index]
        if words[index:index + 3] == ["python", "-m", "pytest"]:
            result.append("pytest")
            index += 3
            continue
        # The tenancy wrapper adds the shard and the database of each process to the command that follows it.
        if words[index:index + 2] == ["bash", ".github/scripts/run-tenancy-shards.sh"]:
            assert words[index + 2] == "MATRIX"
            index += 3
            continue
        if word in {"--ci-shard", "-p"}:
            if word == "-p":
                assert words[index + 1] == "scripts.pytest_shard"
            index += 2
            continue
        if is_pytest and "--" not in result and word in {"-n", "--dist"} and index + 1 < len(words):
            value = words[index + 1]
            # These schedulers assign each test to one worker.
            if (word == "-n" and (value in {"auto", "logical"} or value.isdecimal())) or (
                word == "--dist" and value in {"load", "loadfile", "loadscope", "worksteal"}
            ):
                index += 2
                continue
        if word in CI_ONLY["pytest duration and verbosity reporting"]:
            index += 1
            continue
        result.append(word)
        index += 1
    if result[-1:] == ["--"]:
        result.pop()
    if is_pytest:
        split = result.index("pytest") + 1
        groups = []
        suffix = iter(result[split:])
        for word in suffix:
            groups.append(f"{word}={next(suffix)}" if word == "--max-warnings" else word)
        result = result[:split] + sorted(groups)
    return tuple(result)


def local_commands(root):
    commands = {}
    for lane, steps in {**prepush.lane_steps(root), "light": prepush.light_steps(root)}.items():
        commands[lane] = {}
        for step in steps:
            words = shlex.split(step.command)
            if lane in {"backend", "tenancy"}:
                position = words.index("make")
                output = subprocess.check_output(
                    ["/usr/bin/make", "-n", "-f", "apps/api/scripts/Makefile.tests", words[position + 1]],
                    cwd=root, text=True,
                )
                for line in output.splitlines():
                    if "uv run" in line:
                        expanded = shlex.join(words[:position]) + " " + line
                        commands[lane][normalize(expanded)] = comparable_env({**step.env, **assignments(expanded)}, lane)
            else:
                commands[lane][normalize(step.command)] = comparable_env({**step.env, **assignments(step.command)}, lane)
    return commands


def verify(workflow, root=ROOT):
    jobs = set(workflow["jobs"])
    assert jobs == JOBS, f"api-ci job drift: added={sorted(jobs - JOBS)}, removed={sorted(JOBS - jobs)}"
    local = local_commands(root)
    matched = {lane: set() for lane in local}
    for job, lane in LANE_JOBS.items():
        for step in workflow["jobs"][job]["steps"]:
            command = step.get("run")
            if command is None or command in CI_ONLY["runner setup and private-file removal"]:
                continue
            if command == "make test-docs" and not any((root / "docs/tests").glob("*.py")):
                continue
            normalized = normalize(command)
            assert normalized in local[lane], f"Unmapped {job} step: {step['name']} ({command})"
            expected = comparable_env({**workflow.get("env", {}), **workflow["jobs"][job].get("env", {}),
                                       **step.get("env", {}), **assignments(command)}, lane)
            actual = local[lane][normalized]
            for name in sorted(expected.keys() | actual.keys()):
                assert actual.get(name) == expected.get(name), f"Env drift: {name} ({job}: {step['name']})"
            matched[lane].add(normalized)
    expected_commands = {lane: set(commands) for lane, commands in local.items()}
    expected_commands["light"] -= {
        normalize("uv lock --check"),
        normalize("uv run python apps/api/scripts/check_file_size.py --base origin/main"),
        normalize("uv run python apps/api/scripts/check_repo_rules.py --base origin/main"),
    }
    assert matched == expected_commands, f"Prepush commands differ from api-ci: {expected_commands!r} != {matched!r}"


def test_api_ci_jobs_and_commands_match_local_lanes(capsys):
    verify(yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text()))
    prepush.print_results([])
    assert capsys.readouterr().out.splitlines()[-1] == "Only CI: " + ", ".join(CI_ONLY) + "."


@pytest.mark.parametrize("change", ["job", "step", "each"])
def test_workflow_drift_names_new_job_or_gate(change):
    workflow = deepcopy(yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text()))
    if change == "job":
        workflow["jobs"]["new-job"] = {"steps": []}
        expected = "new-job"
    elif change == "each":
        steps = workflow["jobs"]["backend-tests"]["steps"]
        step = next(step for step in steps if "pytest" in step.get("run", ""))
        step["run"] += " --dist each"
        expected = "--dist each"
    else:
        workflow["jobs"]["frontend-build"]["steps"].append({"name": "New frontend gate", "run": "npm run new-gate"})
        expected = "New frontend gate"
    with pytest.raises(AssertionError, match=expected):
        verify(workflow)


@pytest.mark.parametrize(("job", "step_name", "variable", "value"), [
    ("backend-checks", "Lint (ruff)", "AIW_MODEL_PROVIDER", "smoke"),
    ("backend-tests", None, "AIW_NEW_GATE", "strict"),
    ("backend-tests", None, "AIW_TEST_REQUIRE_DB", "0"),
    ("release-checks", "RLS / tenant-isolation suite (Postgres)", "AIW_TENANCY_TEST_REQUIRE_DB", "0"),
])
def test_environment_drift_names_variable(job, step_name, variable, value):
    workflow = deepcopy(yaml.safe_load((ROOT / ".github/workflows/api-ci.yml").read_text()))
    target = workflow["jobs"][job]
    if step_name is not None:
        target = next(step for step in target["steps"] if step.get("name") == step_name)
    target.setdefault("env", {})[variable] = value
    with pytest.raises(AssertionError, match=variable):
        verify(workflow)


@pytest.mark.parametrize(("old", "new", "variable"), [
    ("AIW_TEST_REQUIRE_DB=1 ", "", "AIW_TEST_REQUIRE_DB"),
    ("OPENBLAS_NUM_THREADS=1", "OPENBLAS_NUM_THREADS=2", "OPENBLAS_NUM_THREADS"),
    ("AIW_TENANCY_TEST_REQUIRE_DB=1", "AIW_TENANCY_TEST_REQUIRE_DB=0", "AIW_TENANCY_TEST_REQUIRE_DB"),
])
def test_recipe_environment_drift_names_variable(checkout, old, new, variable):
    repo, _ = checkout
    recipe = repo / "apps/api/scripts/Makefile.tests"
    recipe.write_text(recipe.read_text().replace(old, new))
    workflow = yaml.safe_load((repo / ".github/workflows/api-ci.yml").read_text())
    with pytest.raises(AssertionError, match=variable):
        verify(workflow, root=repo)

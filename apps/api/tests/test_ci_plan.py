from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from scripts.plan_ci import FRONTEND_DISK_INPUTS, plan_paths, plan_tests


ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize("paths", [
    ["packages/aiw-scoring/docs/library/des_2.md"],
])
def test_generated_rubric_catalogue_requires_platform_checks(paths):
    assert plan_paths(paths) == {
        "platform": True, "frontend_mode": "skip", "tenancy": False, "reason": "no frontend inputs changed",
    }


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


@pytest.fixture
def repository(tmp_path: Path) -> tuple[Path, str]:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.name", "CI test")
    _git(tmp_path, "config", "user.email", "ci@example.invalid")
    (tmp_path / "README.md").write_text("Public documentation\n")
    (tmp_path / "application.py").write_text("print('application')\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "Baseline")
    return tmp_path, _git(tmp_path, "rev-parse", "HEAD")


def _commit(repo: Path, *paths: str) -> None:
    for path in paths:
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("Changed\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "Change")


@pytest.mark.parametrize(
    ("base_ref", "path", "platform", "frontend", "tenancy", "scope"),
    [
        ("main", "spec.md", "false", "skip", "false", "public documentation only"),
        ("main", "architecture/jobs.md", "false", "skip", "false", "public documentation only"),
        ("main", "packages/aiw-scoring/docs/judged-item-format.md", "false", "skip", "false", "public documentation only"),
        ("main", "apps/api/app/services/jobs.py", "true", "skip", "true", "no frontend inputs changed"),
        ("main", "deploy/aws/one-shots/score-promotions.sql", "true", "skip", "true", "no frontend inputs changed"),
        ("main", "deploy/aws/one-shots/job-idempotency.sql", "true", "skip", "true", "no frontend inputs changed"),
        ("main", "apps/app/components/example.tsx", "true", "full", "false", "frontend source or disk input changed"),
        ("stack/01-example", "application.py", "false", "skip", "false", "stack-internal PR"),
    ],
)
def test_pr_emits_plan_for_base_ref_and_changes(repository, tmp_path, base_ref, path, platform, frontend, tenancy, scope):
    repo, base = repository
    _commit(repo, path)
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps({"pull_request": {"base": {"sha": base, "ref": base_ref}}}))
    output = tmp_path / "github-output"
    result = subprocess.run(
        [sys.executable, str(ROOT / "apps/api/scripts/plan_ci.py")],
        cwd=repo,
        env={
            **os.environ,
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_EVENT_PATH": str(event_file),
            "GITHUB_OUTPUT": str(output),
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    plan = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert plan == {"platform": platform, "frontend_mode": frontend, "tenancy": tenancy, "reason": scope}
    scoring_scope = "full suite, 2 shards" if platform == "true" else "skipped, 0 shards"
    assert f"Scoring: {scoring_scope}" in result.stdout


@pytest.mark.parametrize("event_name", ["push", "workflow_dispatch", "merge_group"])
def test_non_pr_events_always_require_all_platform_gates(event_name, tmp_path):
    assert plan_tests(event_name, {}, tmp_path) == {
        "platform": True, "frontend_mode": "full", "tenancy": True, "reason": event_name,
    }


@pytest.mark.parametrize("path", [
    "apps/api/app/resources/deck_template.html",
    ".github/workflows/api-ci.yml",
    ".github/scripts/require-ci-checks.sh",
])
def test_frontend_disk_reads_require_the_full_suite(repository, path):
    repo, base = repository
    _commit(repo, path)
    plan = plan_tests("pull_request", {"pull_request": {"base": {"sha": base, "ref": "main"}}}, repo)
    assert plan["platform"]
    assert plan["frontend_mode"] == "full"


@pytest.mark.parametrize("path", ["README.md", "contracts/"])
def test_external_frontend_inputs_override_public_document_skip(repository, path):
    repo, base = repository
    _commit(repo, path + "nested/input.txt" if path.endswith("/") else path)
    plan = plan_tests("pull_request", {"pull_request": {"base": {"sha": base, "ref": "main"}}}, repo)
    assert plan["platform"]
    assert plan["frontend_mode"] == "full"


@pytest.mark.parametrize(("paths", "platform"), [
    (("CHANGELOG.md",), False),
    ((".release-please-manifest.json",), False),
    (("CHANGELOG.md", ".release-please-manifest.json", "spec.md"), True),
    (("CHANGELOG.md", "apps/api/app/services/jobs.py"), True),
],
    ids=[
        'paths0-False',
        'paths1-False',
        'paths3-True',
        'paths4-True',
    ],
)
def test_release_only_skip_requires_exclusively_release_files(repository, paths, platform):
    repo, base = repository
    _commit(repo, *paths)
    plan = plan_tests("pull_request", {"pull_request": {"base": {"sha": base, "ref": "main"}}}, repo)
    assert plan["platform"] is platform
    assert plan["frontend_mode"] == "skip"


@pytest.mark.parametrize("base_ref,path", [
    ("main", "spec.md"),
    ("main", "CHANGELOG.md"),
    ("stack/previous", "apps/api/app/services/jobs.py"),
])
def test_full_label_overrides_every_pr_skip(repository, base_ref, path):
    repo, base = repository
    _commit(repo, path)
    event = {"pull_request": {"base": {"sha": base, "ref": base_ref}, "labels": [{"name": "ci:full"}]}}
    assert plan_tests("pull_request", event, repo) == {
        "platform": True, "frontend_mode": "full", "tenancy": True, "reason": "ci:full label",
    }


def test_renaming_code_into_documentation_still_requires_platform_gates(repository):
    repo, base = repository
    _git(repo, "mv", "application.py", "architecture.md")
    _git(repo, "commit", "-qm", "Rename")
    assert plan_tests("pull_request", {"pull_request": {"base": {"sha": base, "ref": "main"}}}, repo)["platform"]


def test_missing_base_cannot_produce_a_successful_skip_plan(repository):
    repo, _base = repository
    with pytest.raises(subprocess.CalledProcessError):
        plan_tests("pull_request", {"pull_request": {"base": {"sha": "f" * 40, "ref": "main"}}}, repo)


@pytest.mark.parametrize("base_fields", [{}, {"ref": ""}])
def test_invalid_base_ref_cannot_produce_a_successful_skip_plan(repository, base_fields):
    repo, base = repository
    with pytest.raises(ValueError, match="CI planning requires a pull-request base ref"):
        plan_tests("pull_request", {"pull_request": {"base": {"sha": base, **base_fields}}}, repo)


def test_empty_diff_runs_full_ci(repository):
    repo, base = repository
    plan = plan_tests("pull_request", {"pull_request": {"base": {"sha": base, "ref": "main"}}}, repo)
    assert plan["platform"]
    assert plan["frontend_mode"] == "full"


def _assert_frontend_input_inventory(repo: Path) -> None:
    app = repo / "apps/app"
    tracked = set(_git(repo, "ls-files", "-z").split("\0")) - {""}
    directories = {parent.as_posix() + "/" for name in tracked for parent in Path(name).parents}
    suffixes = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
    excluded = {"node_modules", ".next", "out", "dist", "build", "coverage"}
    external = set()
    for name in sorted(tracked):
        source_file = repo / name
        if not source_file.is_relative_to(app) or source_file.suffix not in suffixes:
            continue
        if excluded.intersection(source_file.relative_to(app).parts):
            continue
        source = source_file.read_text()
        # Scripts construct APP_DIR from their module directory. Resolve those
        # paths there, rather than mistaking ".." for a read of the cwd's parent.
        if "const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url))" in source:
            source = re.sub(
                r'''\bresolve\(SCRIPT_DIR,\s*(["'])([^"']+)\1\)''',
                lambda match: "" if (source_file.parent / match[2]).resolve().is_relative_to(app) else match[0],
                source,
            )
        imports = {
            literal for _, literal in re.findall(
                r'''(?:\bfrom\s*|\b(?:import|require)\s*(?:\(\s*)?)(["'`])([^"'`\n]+)\1''', source,
            )
        }
        literals = set(imports)
        if re.search(r'''["'](?:node:)?fs(?:/promises)?["']''', source):
            literals.update(literal for _, literal in re.findall(r'''(["'`])([^"'`\n]+)\1''', source))
        # Grep path literals in fs readers, including helper arguments and scan
        # roots. A leading interpolation supplies a root; later ones vary filenames.
        # Imports (including ?raw) read disk without needing an fs import.
        for literal in literals:
            prefix = re.sub(r"^\$\{[^}]+\}/?", "", literal).split("${", 1)[0].split("?", 1)[0]
            if not prefix:
                continue
            bases: tuple[Path, ...] = (repo, app, source_file.parent)
            if literal in imports and not literal.startswith("${"):
                bases = (source_file.parent,)
                if prefix.startswith("@/"):
                    prefix = prefix[2:]
                    bases = (app,)
            for base in bases:
                path = (base / prefix).resolve()
                if path == repo or not path.is_relative_to(repo) or path.is_relative_to(app):
                    continue
                relative = path.relative_to(repo).as_posix()
                candidates = {relative}
                if literal in imports and not path.suffix:
                    candidates.update(relative + suffix for suffix in suffixes)
                external.update(candidates & tracked)
                if relative + "/" in directories:
                    external.add(relative + "/")
    assert external, "No external filesystem inputs found; check the test scanner"
    missing = {
        path for path in external if not any(
            path.startswith(watched) if watched.endswith("/") else path == watched
            for watched in FRONTEND_DISK_INPUTS
        )
    }
    assert not missing, f"Add frontend filesystem inputs to FRONTEND_DISK_INPUTS: {sorted(missing)}"


def test_frontend_filesystem_reads_are_in_the_planner_inventory():
    _assert_frontend_input_inventory(ROOT)


@pytest.mark.parametrize(("source_path", "source"), [
    pytest.param("__tests__/reader.test.ts", "readFileSync('../api/unlisted.ts', 'utf8');", id="plain-literal"),
    pytest.param("__tests__/reader.test.ts", "readFileSync(`${repoRoot}/apps/api/unlisted.ts`, 'utf8');",
                 id="leading-interpolation"),
    pytest.param("__tests__/reader.test.ts", "import fixture from '../../api/unlisted.ts?raw';", id="raw-import"),
    pytest.param("__tests__/reader.test.ts", "import fixture from '../../api/unlisted';", id="external-import"),
    pytest.param("helpers/reader.ts", "const SCRIPT_DIR = dirname(fileURLToPath(import.meta.url));\n"
                 "readFileSync(resolve(SCRIPT_DIR, '../../api/unlisted.ts'), 'utf8');", id="module-directory-read"),
    pytest.param("helpers/reader.js", "readFileSync('../api/unlisted.ts', 'utf8');", id="helper-js"),
])
def test_frontend_inventory_rejects_unlisted_disk_reads(repository, source_path, source):
    repo, _base = repository
    known_reader = repo / "apps/app/__tests__/known.test.ts"
    known_reader.parent.mkdir(parents=True)
    known_reader.write_text("import { readFileSync } from 'node:fs';\nreadFileSync('../../README.md', 'utf8');\n")
    _git(repo, "add", ".")
    _assert_frontend_input_inventory(repo)
    external = repo / "apps/api/unlisted.ts"
    external.parent.mkdir(parents=True)
    external.write_text("export default {};\n")
    reader = repo / "apps/app" / source_path
    reader.parent.mkdir(parents=True, exist_ok=True)
    fs_import = "import { readFileSync } from 'node:fs';\n" if "readFileSync" in source else ""
    reader.write_text(fs_import + source + "\n")
    _git(repo, "add", ".")
    with pytest.raises(AssertionError, match="apps/api/unlisted.ts"):
        _assert_frontend_input_inventory(repo)

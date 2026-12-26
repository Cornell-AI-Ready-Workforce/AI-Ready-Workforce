"""Exercise CI sharding through real pytest collection and worker execution."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[3]


def _pytest(directory, *args):
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "scripts.pytest_shard", *args],
        cwd=directory,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT / "apps/api"),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "PYTEST_ADDOPTS": "",
        },
        capture_output=True,
        text=True,
    )


def _collected(result):
    assert result.returncode == 0, result.stdout + result.stderr
    return [line for line in result.stdout.splitlines() if "::" in line]


@pytest.mark.parametrize("count", [8, 11])
def test_shards_partition_files_and_preserve_failures(tmp_path, count):
    (tmp_path / "nested").mkdir()
    for index in range(24):
        folder = tmp_path / "nested" if index % 2 else tmp_path
        (folder / f"test_{index}.py").write_text(
            "import pytest\n"
            "@pytest.mark.parametrize('value', range(3))\n"
            f"def test_value(value):\n    assert (value, {index}) != (1, 7)\n"
        )
    expected = _collected(_pytest(tmp_path, "--collect-only", "-q"))
    partitions = []
    outcomes = []
    for index in range(1, count + 1):
        shard = f"{index}/{count}"
        partitions.append(_collected(_pytest(tmp_path, "--ci-shard", shard, "--collect-only", "-q")))
        run = _pytest(tmp_path, "-p", "xdist.plugin", "--ci-shard", shard, "-n", "2", "-q")
        outcomes.append(run.returncode)
    assert all(partitions)
    assert sorted(case for partition in partitions for case in partition) == sorted(expected)
    assert sorted(outcomes) == [0] * (count - 1) + [1]


def test_every_repository_test_file_belongs_to_one_shard():
    from scripts.pytest_shard import DURATIONS, assign_shards

    recorded = json.loads(DURATIONS.read_text())
    for folder, count in (("apps/api/tests", 11), ("apps/api/tests_tenancy_postgres", 8)):
        files = {path.relative_to(ROOT).as_posix() for path in (ROOT / folder).rglob("test_*.py")}
        shard_of = assign_shards(files, recorded["files"], recorded["default"], count)
        assert set(shard_of) == files
        assert set(shard_of.values()) == set(range(count))


def test_a_file_outside_the_partition_fails_the_run(tmp_path):
    (tmp_path / "test_example.py").write_text("def test_example(): pass\n")
    (tmp_path / "conftest.py").write_text(
        "import pytest\n"
        "def pytest_collection_modifyitems(config, items):\n"
        "    config.pluginmanager.get_plugin('ci-file-shard').selected.clear()\n"
    )
    codes = {_pytest(tmp_path, "--ci-shard", f"{index}/8", "-q").returncode for index in range(1, 9)}
    # Exit 5 is an empty shard; pytest reports it as a failure.
    assert codes == {4, 5}


def test_slow_cases_start_first_and_no_case_is_lost():
    from types import SimpleNamespace

    from scripts.pytest_shard import slow_cases_first

    items = [SimpleNamespace(nodeid=name) for name in "abcdef"]
    assert "".join(item.nodeid for item in slow_cases_first(items, {"e": 9.0, "c": 5.0, "gone": 7.0})) == "eacbdf"
    assert "".join(item.nodeid for item in slow_cases_first(items[:3], {"a": 1.0, "b": 2.0, "c": 3.0})) == "cba"


def test_invalid_shard_cannot_report_a_passing_run(tmp_path):
    (tmp_path / "test_example.py").write_text("def test_example(): pass\n")
    for shard in ("1/1", "0/8", "9/8", "1/3", "0/11", "12/11", "1/0", "invalid"):
        result = _pytest(tmp_path, "--ci-shard", shard, "-q")
        assert result.returncode == 4, (shard, result.stdout, result.stderr)
        assert "--ci-shard" in result.stderr


def test_duration_update_merges_every_shard_record():
    from scripts.pytest_shard import DURATIONS, LOG_MARKER
    from scripts.update_ci_test_durations import merge_records

    def line(shard, files, slow):
        record = json.dumps({"files": files, "slow": slow})
        return f"backend-tests ({shard})\tRun tests\t2026-11-02T06:31:07Z {LOG_MARKER}{record}"

    log = "\n".join([line(1, {"b.py": 3.0, "a.py": 2.0}, {"b.py::slow": 3.0}), "unrelated output",
                     *(line(shard, {f"c{shard}.py": 1.0}, {}) for shard in range(2, 20))])
    merged = merge_records(log)
    assert merged["default"] == round(23 / 20, 2)
    assert merged["slow"] == {"b.py::slow": 3.0}
    assert list(merged["files"])[:2] == ["a.py", "b.py"] and len(merged["files"]) == 20
    with pytest.raises(SystemExit, match="expected 19 shard duration records, found 18"):
        merge_records(log.split("\n", 2)[2])
    committed = json.loads(DURATIONS.read_text())
    assert set(committed) == {"default", "files", "slow"} and committed["default"] > 0

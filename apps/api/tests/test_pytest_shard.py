"""Exercise CI sharding through real pytest collection and worker execution."""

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


@pytest.mark.parametrize("count", [8, 11])
def test_shards_partition_parametrized_cases_and_preserve_failures(tmp_path, count):
    (tmp_path / "test_examples.py").write_text(
        "import pytest\n"
        "@pytest.mark.parametrize('value', range(20))\n"
        "def test_value(value):\n"
        "    assert value != 7\n"
    )
    baseline = _pytest(tmp_path, "--collect-only", "-q")
    assert baseline.returncode == 0, baseline.stderr
    expected = {line for line in baseline.stdout.splitlines() if "::" in line}
    partitions = []
    outcomes = []
    for index in range(1, count + 1):
        shard = f"{index}/{count}"
        result = _pytest(tmp_path, "--ci-shard", shard, "--collect-only", "-q")
        assert result.returncode == 0, result.stderr
        partitions.append({line for line in result.stdout.splitlines() if "::" in line})
        run = _pytest(tmp_path, "-p", "xdist.plugin", "--ci-shard", shard, "-n", "2", "-q")
        outcomes.append(run.returncode)
    assert all(partitions)
    assert sum(map(len, partitions)) == len(expected)
    assert set.union(*partitions) == expected
    assert sorted(outcomes) == [0] * (count - 1) + [1]


def test_invalid_shard_cannot_report_a_passing_run(tmp_path):
    (tmp_path / "test_example.py").write_text("def test_example(): pass\n")
    for shard in ("1/1", "0/8", "9/8", "1/3", "0/11", "12/11", "1/0", "invalid"):
        result = _pytest(tmp_path, "--ci-shard", shard, "-q")
        assert result.returncode == 4, (shard, result.stdout, result.stderr)
        assert "--ci-shard" in result.stderr


def test_duration_update_merges_every_shard_record():
    import json

    from scripts.pytest_shard import DURATIONS, LOG_MARKER
    from scripts.update_ci_test_durations import merge_records

    def line(shard, durations, rest_seconds, rest_count):
        record = {"durations": durations, "rest_seconds": rest_seconds, "rest_count": rest_count}
        return f"backend-tests ({shard})\tRun tests\t2026-11-02T06:31:07Z {LOG_MARKER}{json.dumps(record)}"

    log = "\n".join([line(1, {"b::slow": 3.0, "a::slow": 2.0}, 1.0, 4), "unrelated output",
                     *(line(shard, {}, 1.0, 4) for shard in range(2, 20))])
    assert merge_records(log) == {"default": 0.25, "durations": {"a::slow": 2.0, "b::slow": 3.0}}
    with pytest.raises(SystemExit, match="expected 19 shard duration records, found 18"):
        merge_records(log.split("\n", 2)[2])
    committed = json.loads(DURATIONS.read_text())
    assert set(committed) == {"default", "durations"} and committed["default"] > 0

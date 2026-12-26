"""Partition backend and tenancy test files across CI runners by recorded duration."""

from fnmatch import fnmatch
import json
from pathlib import Path

import pytest

DURATIONS = Path(__file__).with_name("ci_test_durations.json")
# Cases at or above this many seconds are recorded by node ID, so that each runner starts them first.
SLOW_CASE_SECONDS = 2.0
LOG_MARKER = "ci-durations "
SHARD_COUNTS = (8, 11)


def pytest_addoption(parser):
    parser.addoption(
        "--ci-shard",
        choices=tuple(f"{index}/{count}" for count in SHARD_COUNTS for index in range(1, count + 1)),
        help="CI runner index/count: eight tenancy shards or eleven backend shards",
    )


def assign_shards(files, weights, default, count):
    """Longest-first greedy assignment; every runner computes the same result from the same file list."""
    loads = [0.0] * count
    shard_of = {}
    for file in sorted(files, key=lambda file: (-weights.get(file, default), file)):
        shard = min(range(count), key=loads.__getitem__)
        shard_of[file] = shard
        loads[shard] += weights.get(file, default)
    return shard_of


def slow_cases_first(items, slow):
    """Start the slowest cases first, each followed by a quick one: a worker holds two cases at a time."""
    first = sorted((item for item in items if item.nodeid in slow), key=lambda item: (-slow[item.nodeid], item.nodeid))
    rest = [item for item in items if item.nodeid not in slow]
    paired = [item for pair in zip(first, rest) for item in pair]
    return paired + first[len(rest):] + rest[len(first):]


class DurationRecorder:
    """Prints this shard's durations so update_ci_test_durations.py can read them from the job log."""

    def __init__(self):
        self.seconds = {}

    def pytest_runtest_logreport(self, report):
        self.seconds[report.nodeid] = self.seconds.get(report.nodeid, 0.0) + report.duration

    def pytest_terminal_summary(self, terminalreporter):
        files = {}
        for nodeid, value in self.seconds.items():
            file = nodeid.split("::", 1)[0]
            files[file] = files.get(file, 0.0) + value
        record = {
            "files": {file: round(value, 2) for file, value in files.items()},
            "slow": {nodeid: round(value, 2) for nodeid, value in self.seconds.items() if value >= SLOW_CASE_SECONDS},
        }
        terminalreporter.write_line(LOG_MARKER + json.dumps(record, sort_keys=True, separators=(",", ":")))


class FileShard:
    """Collects one shard's test files only. A runner skips the import of every other test file."""

    def __init__(self, config, index, count):
        self.recorded = json.loads(DURATIONS.read_text())
        self.patterns = config.getini("python_files")
        self.root = config.rootpath
        roots = [Path(config.invocation_params.dir, arg.split("::", 1)[0]) for arg in config.args]
        self.files = {self.name(path) for root in roots for path in ([root] if root.is_file() else root.rglob("*.py"))
                      if self.is_test_file(path)}
        weights = self.recorded["files"]
        shard_of = assign_shards(self.files, weights, self.recorded["default"], count)
        self.selected = {file for file, shard in shard_of.items() if shard == index - 1}

    def is_test_file(self, path):
        return any(fnmatch(path.name, pattern) for pattern in self.patterns)

    def name(self, path):
        return path.relative_to(self.root).as_posix()

    def pytest_ignore_collect(self, collection_path):
        if collection_path.is_file() and self.is_test_file(collection_path):
            name = self.name(collection_path)
            if name in self.files and name not in self.selected:
                return True
        return None

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config, items):
        # Every shard would run a case from a file outside the partition, and hide the mistake.
        unassigned = sorted({self.name(item.path) for item in items} - self.selected)
        if unassigned:
            raise pytest.UsageError(f"--ci-shard collected files outside its shard: {unassigned}")
        if hasattr(config, "workerinput"):
            items[:] = slow_cases_first(items, self.recorded["slow"])


def pytest_configure(config):
    value = config.getoption("ci_shard")
    if value is None:
        return
    config.pluginmanager.register(FileShard(config, *map(int, value.split("/"))), "ci-file-shard")
    # xdist workers forward their reports to the controller, which records and prints once.
    if not hasattr(config, "workerinput"):
        config.pluginmanager.register(DurationRecorder(), "ci-duration-recorder")
        # Large chunks would hand one worker all of the slow cases at the front.
        if getattr(config.option, "maxschedchunk", 1) is None:
            config.option.maxschedchunk = 1

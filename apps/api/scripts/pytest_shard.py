"""Partition scoring, backend and tenancy cases across CI runners by recorded duration."""

import json
from pathlib import Path

DURATIONS = Path(__file__).with_name("ci_test_durations.json")
# Cases at or above this many seconds are recorded by node ID; faster cases share one mean weight.
RECORD_MIN_SECONDS = 0.5
LOG_MARKER = "ci-durations "


def pytest_addoption(parser):
    parser.addoption(
        "--ci-shard",
        choices=tuple(f"{index}/{count}" for count in (2, 8) for index in range(1, count + 1)),
        help="CI runner index/count: two scoring shards, or eight tenancy or backend shards",
    )


def assign_shards(nodeids, weights, default, count):
    """Longest-first greedy assignment; every runner computes the same result from the same collection."""
    loads = [0.0] * count
    shard_of = {}
    for nodeid in sorted(nodeids, key=lambda nodeid: (-weights.get(nodeid, default), nodeid)):
        shard = min(range(count), key=loads.__getitem__)
        shard_of[nodeid] = shard
        loads[shard] += weights.get(nodeid, default)
    return shard_of


class DurationRecorder:
    """Prints this shard's case durations so update_ci_test_durations.py can read them from the job log."""

    def __init__(self):
        self.seconds = {}

    def pytest_runtest_logreport(self, report):
        self.seconds[report.nodeid] = self.seconds.get(report.nodeid, 0.0) + report.duration

    def pytest_terminal_summary(self, terminalreporter):
        slow = {nodeid: round(value, 2) for nodeid, value in self.seconds.items() if value >= RECORD_MIN_SECONDS}
        rest = [value for value in self.seconds.values() if value < RECORD_MIN_SECONDS]
        record = {"durations": slow, "rest_seconds": round(sum(rest), 2), "rest_count": len(rest)}
        terminalreporter.write_line(LOG_MARKER + json.dumps(record, sort_keys=True, separators=(",", ":")))


def pytest_configure(config):
    # xdist workers forward their reports to the controller, which records and prints once.
    if config.getoption("ci_shard") and not hasattr(config, "workerinput"):
        config.pluginmanager.register(DurationRecorder(), "ci-duration-recorder")


def pytest_collection_modifyitems(config, items):
    value = config.getoption("ci_shard")
    if value is None:
        return
    index, count = map(int, value.split("/"))
    recorded = json.loads(DURATIONS.read_text())
    shard_of = assign_shards([item.nodeid for item in items], recorded["durations"], recorded["default"], count)
    selected, deselected = [], []
    for item in items:
        (selected if shard_of[item.nodeid] == index - 1 else deselected).append(item)
    items[:] = selected
    config.hook.pytest_deselected(items=deselected)

"""Library units and saved answers on the existing synthetic packet."""

import json
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import unit_fixture
from test_engine_packet import A1, A2, write_snapshot
from test_engine_score import COHORT, snapshot_rows
from unit_fixture import BINDING, RUBRIC, recovery_day_files

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.unit import compile_unit

FIXTURES = Path(__file__).parent / "fixtures"


def acme_files():
    root = FIXTURES / "library_acme_ferry"
    return {str(path.relative_to(root)): path.read_text() for path in root.rglob("*.json")}


def acme_unit():
    return compile_unit(
        acme_files(), "scenario/acme_ferry-rubric.json", "scenario/acme_ferry-binding.json",
    )


def library_files(removed=()):
    from aiw_scoring.library import library_root, load_snapshot, sha

    files = recovery_day_files()
    data = json.loads(files[RUBRIC])
    snapshot = load_snapshot()
    data["library"] = dict(snapshot=dict(
        file="src/aiw_research/schemas/library/snapshots/s1.json", block="document",
        sha256=sha((library_root() / "snapshots/s1.json").read_bytes()),
    ), items={key: value for key, value in snapshot["items"].items() if key not in removed})
    files[RUBRIC] = json.dumps(data)
    return files


def library_unit(removed=()):
    return compile_unit(library_files(removed), RUBRIC, BINDING)


def saved_acme(root):
    resolved = acme_unit()
    rows = snapshot_rows()
    for row in rows.values():
        brief = row["sessions"][0]["policy"]["cowork_brief"]
        brief["deliverables"].append(dict(brief["deliverables"][0], key="rider_notice"))
    snapshot = write_snapshot(root / "aiw-run-synthetic", rows)
    inputs = packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT)
    original = unit_fixture.answers

    def answers(facts):
        rows = {dim: json.loads(value) for dim, value in original(facts).items()}
        rows["delegation"]["del_choices"][0]["id"] = facts["open_choices"][0]["id"]
        rows["diligence"]["dil_general_checks"][0]["basis"] = facts["sources"][0]["id"]
        rows["diligence"]["dil_unshared_removals"] = []
        return {dim: json.dumps(value) for dim, value in rows.items()}

    result = {}
    with patch.object(unit_fixture, "answers", answers):
        for sid in (A1, A2):
            scored, _, _, cards = unit_fixture.score_and_write(resolved, *inputs[sid])
            result[str(scored.task)] = dict(
                levels=scored.levels,
                statuses={dim: cell["item_statuses"] for dim, cell in scored.cells.items()},
                cards=asdict(cards),
            )
    return json.loads(json.dumps(result))

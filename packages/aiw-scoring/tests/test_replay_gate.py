"""replay_gate compare: both numbers, the limits stored with the baseline, and the receipt."""

import importlib
import json
from pathlib import Path

import pytest

from aiw_scoring.replay_gate import ReplayGateRefusal, compare

SKILLS = ("description", "delegation", "discernment", "diligence")
SESSIONS = [f"synthetic-session-{number:02}" for number in range(10)]
FIRST, SECOND = SESSIONS[:2]
# The candidate of the `folder` fixture sits exactly on the first three limits.
LIMITS = {
    "changed_levels": 8 / 120,
    "largest_skill_shift": 0.2,
    "skill_shift": {"delegation": 0.2, "description": 0.1, "discernment": 0.1, "diligence": 0.1},
}


def table(path, changes=(), sessions=SESSIONS, header="session_id,dimension,level"):
    """Level 3 in every cell, except the {(session, skill): level} changes."""
    levels = {(session, skill): 3 for session in sessions for skill in SKILLS} | dict(changes)
    rows = [f"{session},{skill},{level}" for (session, skill), level in levels.items()]
    path.write_text("\n".join([header, *rows]) + "\n")
    return path


def settings(folder, limits=LIMITS, tables=("a.csv", "b.csv", "c.csv")):
    (folder / "baseline.json").write_text(json.dumps(dict(limits=limits, tables=tables)))


@pytest.fixture
def folder(tmp_path):
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    table(baseline / "a.csv")
    table(baseline / "b.csv", {(FIRST, "description"): 4})
    table(baseline / "c.csv", {(SECOND, "diligence"): 2})
    settings(baseline)
    return baseline


@pytest.fixture
def candidate(tmp_path):
    changes = {(FIRST, "delegation"): 4, (SECOND, "delegation"): 4}
    return table(tmp_path / "candidate.csv", changes)


def test_compare_counts_each_baseline_table_and_a_number_on_its_limit_is_within(folder, candidate):
    receipt = compare(candidate, folder)

    assert receipt["verdict"] == "within limits"
    assert receipt["limits_exceeded"] == []
    assert receipt["changed_levels"] == dict(changed=8, compared=120, share=8 / 120, limit=8 / 120)
    assert receipt["largest_skill_shift"] == dict(skill="delegation", shift=0.2, limit=0.2)
    assert receipt["skill_shift"] == {
        "description": dict(shift=-1 / 30, limit=0.1),
        "delegation": dict(shift=0.2, limit=0.2),
        "discernment": dict(shift=0, limit=0.1),
        "diligence": dict(shift=1 / 30, limit=0.1),
    }
    assert receipt["changed_items"] == [
        dict(
            session_id=session,
            skill=skill,
            candidate=level,
            baseline=dict(zip(("a.csv", "b.csv", "c.csv"), levels, strict=True)),
        )
        for session, skill, level, levels in [
            (FIRST, "delegation", 4, (3, 3, 3)),
            (FIRST, "description", 3, (3, 4, 3)),
            (SECOND, "delegation", 4, (3, 3, 3)),
            (SECOND, "diligence", 3, (3, 3, 2)),
        ]
    ]


@pytest.mark.parametrize(
    ("limits", "exceeded"),
    [
        (LIMITS | {"changed_levels": 0.066}, ["changed_levels"]),
        (LIMITS | {"largest_skill_shift": 0.199}, ["largest_skill_shift"]),
        (
            LIMITS | {"skill_shift": LIMITS["skill_shift"] | {"delegation": 0.199}},
            ["skill_shift.delegation"],
        ),
    ],
)
def test_each_stored_limit_alone_puts_the_candidate_outside(folder, candidate, limits, exceeded):
    settings(folder, limits)

    receipt = compare(candidate, folder)

    assert (receipt["verdict"], receipt["limits_exceeded"]) == ("outside limits", exceeded)


def test_a_fall_in_one_skill_counts_like_a_rise(folder, tmp_path):
    falls = {(session, "discernment"): 2 for session in SESSIONS[:3]}

    receipt = compare(table(tmp_path / "low.csv", falls), folder)

    assert receipt["largest_skill_shift"] == dict(skill="discernment", shift=-0.3, limit=0.2)
    assert "skill_shift.discernment" in receipt["limits_exceeded"]


def test_a_baseline_table_is_compared_with_the_other_two_only(folder):
    receipt = compare(folder / "b.csv", folder)

    assert receipt["baseline"]["left_out"] == ["b.csv"]
    assert receipt["changed_levels"]["changed"] == 3
    assert receipt["changed_levels"]["compared"] == 80
    assert all(set(item["baseline"]) == {"a.csv", "c.csv"} for item in receipt["changed_items"])


def reverse_rows(source, path):
    """The same levels in another file: rows in reverse order and one more column."""
    header, *rows = source.read_text().splitlines()
    path.write_text("\n".join([f"{header},note", *(f"{row},x" for row in reversed(rows))]) + "\n")
    return path


def test_a_stored_pass_is_left_out_by_its_levels_and_not_by_its_file(folder, tmp_path):
    same_levels = reverse_rows(folder / "b.csv", tmp_path / "reversed.csv")

    receipt, stored = compare(same_levels, folder), compare(folder / "b.csv", folder)

    assert receipt["candidate"]["sha256"] != receipt["baseline"]["tables"]["b.csv"]
    assert receipt | dict(candidate=None) == stored | dict(candidate=None)


def bad_candidate(**kwargs):
    return lambda folder, path: table(path, **kwargs)


def bad_baseline(**kwargs):
    return lambda folder, path: settings(folder, **kwargs)


@pytest.mark.parametrize(
    ("damage", "code"),
    [
        (bad_candidate(sessions=SESSIONS[1:]), "candidate_cells_differ"),
        (bad_candidate(sessions=[*SESSIONS, "extra"]), "candidate_cells_differ"),
        (bad_candidate(changes={(FIRST, "delegation"): 6}), "level_invalid"),
        (bad_candidate(changes={(FIRST, "delegation"): ""}), "level_invalid"),
        (bad_candidate(header="session_id,dimension,score"), "column_missing"),
        (
            lambda folder, path: path.write_text(path.read_text() + f"{FIRST},delegation,3\n"),
            "cell_repeated",
        ),
        (lambda folder, path: path.unlink(), "file_unreadable"),
        (bad_baseline(tables=("a.csv", "b.csv")), "baseline_needs_three_tables"),
        (bad_baseline(tables=None), "baseline_needs_three_tables"),
        (bad_baseline(tables=(1, 2, 3)), "baseline_needs_three_tables"),
        (bad_baseline(tables=("a.csv", "b.csv", "b.csv")), "baseline_table_repeated"),
        (
            lambda folder, path: reverse_rows(folder / "b.csv", folder / "c.csv"),
            "baseline_table_repeated",
        ),
        (bad_baseline(limits=LIMITS | {"skill_shift": {}}), "limits_invalid"),
        (bad_baseline(limits=LIMITS | {"changed_levels": None}), "limits_invalid"),
        (bad_baseline(limits=LIMITS | {"changed_levels": float("inf")}), "limits_invalid"),
        (bad_baseline(limits=LIMITS | {"changed_levels": float("nan")}), "limits_invalid"),
        (
            lambda folder, path: table(folder / "c.csv", sessions=SESSIONS[1:]),
            "baseline_cells_differ",
        ),
    ],
)
def test_input_that_cannot_give_a_true_number_is_refused(folder, candidate, damage, code):
    damage(folder, candidate)

    with pytest.raises(ReplayGateRefusal, match=f"^replay_gate_{code}(:|$)"):
        compare(candidate, folder)


@pytest.fixture
def command(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    return importlib.import_module("replay_gate").main


@pytest.mark.parametrize("limit", [0.2, 0.1])
def test_the_command_is_advisory_and_keeps_session_ids_in_the_receipt(
    command, capsys, folder, candidate, tmp_path, limit
):
    settings(folder, LIMITS | {"largest_skill_shift": limit})
    out = tmp_path / "receipt.json"

    code = command(
        ["compare", "--candidate", str(candidate), "--baseline", str(folder), "--receipt", str(out)]
    )

    printed = capsys.readouterr().out
    receipt = json.loads(out.read_text())
    assert code == 0
    assert printed.splitlines()[0] == receipt["verdict"]
    assert receipt["verdict"] == ("within limits" if limit == 0.2 else "outside limits")
    assert "0.0667" in printed and "+0.2000" in printed
    assert FIRST not in printed
    assert receipt == compare(candidate, folder)


def test_the_command_refuses_with_a_code_and_writes_no_receipt(
    command, capsys, folder, candidate, tmp_path
):
    table(candidate, sessions=SESSIONS[1:])
    out = tmp_path / "receipt.json"

    code = command(
        ["compare", "--candidate", str(candidate), "--baseline", str(folder), "--receipt", str(out)]
    )

    assert code == 2
    assert json.loads(capsys.readouterr().out) == dict(refusal="replay_gate_candidate_cells_differ")
    assert not out.exists()


@pytest.mark.parametrize(
    ("place", "code"),
    [
        ("checkout/private", "score_versions_output_in_git"),
        ("missing", "replay_gate_receipt_not_written"),
    ],
)
def test_the_command_refuses_a_receipt_in_a_checkout_or_a_missing_folder(
    command, capsys, folder, candidate, tmp_path, place, code
):
    (tmp_path / "checkout" / ".git").mkdir(parents=True)
    (tmp_path / "checkout" / "private").mkdir()
    before = sorted(tmp_path.rglob("*"))
    out = tmp_path / place / "receipt.json"

    exit_code = command(
        ["compare", "--candidate", str(candidate), "--baseline", str(folder), "--receipt", str(out)]
    )

    assert exit_code == 2
    assert json.loads(capsys.readouterr().out) == dict(refusal=code)
    assert sorted(tmp_path.rglob("*")) == before

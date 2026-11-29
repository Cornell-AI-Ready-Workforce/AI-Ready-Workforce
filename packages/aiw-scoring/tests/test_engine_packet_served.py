"""The Task 1 report the loader reads when derived scores hold score versions, on synthetic rows."""

import pytest
from test_engine_packet import A1, A2, B1, LABEL, ORDER, SERVED, bodies, write_snapshot

from aiw_scoring import packets
from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_packet import render_packet

COHORT = (A1, A2)
# Picking this record instead of SERVED removes the report text from the Task 2 mask.
VERSION = {"version_label": "recovery_day_v1", "levels": {"description": 3}}


def score(sid, record, **flag):
    return dict(session_id=sid, session_record=record, **flag)


def task2_input(root):
    return packet_inputs_from_snapshot(root, [A2], COHORT)[A2]


@pytest.mark.parametrize("served_first", [True, False])
def test_the_served_row_is_the_task1_report(tmp_path, served_first):
    rows = [score(A1, SERVED, served=True), score(A1, VERSION, served=False)]
    # Another person's rows carry no flag; only the Task 1 partner rows are read.
    others = [score(B1, VERSION), score(B1, VERSION)]
    scores = [*(rows if served_first else rows[::-1]), *others]
    first, context = task2_input(write_snapshot(tmp_path / "versions", bodies(), scores=scores))
    assert context.session_record == SERVED
    _, single = task2_input(write_snapshot(tmp_path / "single", bodies()))
    text = render_packet(first, dimension_order=ORDER, facts_label=LABEL, task1=context).text
    expected = render_packet(first, dimension_order=ORDER, facts_label=LABEL, task1=single).text
    assert text == expected
    assert text.count(packets.FEEDBACK_MARK) == 2


@pytest.mark.parametrize(
    "flags,code",
    [
        ((True, True), "task1_report_served_not_unique"),
        ((False, False), "task1_report_served_not_unique"),
        ((True, None), "task1_report_served_flag_invalid"),
        ((True, 1), "task1_report_served_flag_invalid"),
    ],
)
def test_score_versions_need_exactly_one_served_row(tmp_path, flags, code):
    scores = [
        score(A1, record, **({} if flag is None else {"served": flag}))
        for record, flag in zip((SERVED, VERSION), flags, strict=True)
    ]
    root = write_snapshot(tmp_path / "snap", bodies(), scores=scores)
    with pytest.raises(ValueError, match=f"^{code}$"):
        task2_input(root)


@pytest.mark.parametrize(
    "scores,expected",
    [
        ([score(A1, SERVED)], SERVED),
        ([score(A1, SERVED, served=True)], SERVED),
        ([score(A1, SERVED, served=False)], SERVED),
        ([], None),
    ],
)
def test_one_row_or_none_reads_as_before(tmp_path, scores, expected):
    root = write_snapshot(tmp_path / "snap", bodies(), scores=scores)
    assert task2_input(root)[1].session_record == expected

"""Compare Assistant proposals with participant saves at every line and gap."""

import pytest
from test_edit_conflict_order import proposal

from app.services.candidate_workspace_turn.edit_conflict import ParticipantEditConflict


def cases():
    for size in range(4, 11):
        lines = [f"Step {i + 1}" for i in range(size)]
        for i in range(size):
            saved = lines[:i] + lines[i + 1:]
            for j in range(size):
                key = f"{size}-{i}-to-{j}"
                restored = saved[:j] + [lines[i]] + saved[j:]
                yield pytest.param(lines, saved, restored, i == j, id=f"restore-{key}")
                if j != i:
                    extra = saved[:j] + ["Extra"] + saved[j:]
                    yield pytest.param(lines, saved, extra, False, id=f"independent-{key}")

        for name, first in (("rotate", lines[-1]), ("insert-and-drop", "Extra")):
            saved = [first, *lines[:-1]]
            for j in range(1, size):
                revised = saved[:j] + ["Revision"] + saved[j + 1:]
                yield pytest.param(lines, saved, revised, False, id=f"{name}-{size}-{j}")
            yield pytest.param(lines, saved, lines, True, id=f"undo-{name}-{size}")

        dates = ["Date: TBD" if j % 2 == 0 else f"Item {j}" for j in range(2 * size - 1)]
        for i in range(2, len(dates) - 1, 2):
            saved = dates[:i] + ["Date: March 3"] + dates[i + 1:]
            for heading in ([], ["Plan"]):
                for overwrite in (False, True):
                    value = "Date: April 3" if overwrite else saved[i]
                    proposed = heading + saved[:i] + [value] + saved[i + 1:] + ["Speaker: Kim", "Date: TBD"]
                    key = f"{size}-{i}-heading-{bool(heading)}-overwrite-{overwrite}"
                    yield pytest.param(dates, saved, proposed, overwrite, id=f"placeholder-{key}")


@pytest.mark.parametrize("before,saved,proposed,conflict", list(cases()))
def test_saved_edit(monkeypatch, before, saved, proposed, conflict):
    versions = ("\n".join(lines) for lines in (before, saved, proposed))
    if conflict:
        with pytest.raises(ParticipantEditConflict):
            proposal(monkeypatch, *versions)
    else:
        proposal(monkeypatch, *versions)


@pytest.mark.parametrize("size,removed,neighbor", [
    (size, removed, neighbor)
    for size in range(4, 11)
    for removed in range(size)
    for neighbor in (removed - 1, removed + 1) if 0 <= neighbor < size
])
def test_restore_with_neighbor_rewrite(monkeypatch, size, removed, neighbor):
    before = [f"Step {i + 1}" for i in range(size)]
    saved = before[:removed] + before[removed + 1:]
    proposed = before.copy()
    proposed[neighbor] += "."
    with pytest.raises(ParticipantEditConflict):
        proposal(monkeypatch, "\n".join(before), "\n".join(saved), "\n".join(proposed))


@pytest.mark.parametrize("size,removed", [(n, i) for n in range(3, 9) for i in range(1, n)])
def test_paragraph_restored_after_rewriting_its_predecessor(monkeypatch, size, removed):
    before = [f"Para {i + 1}" for i in range(size)]
    saved = before[:removed] + before[removed + 1:]
    proposed = before.copy()
    proposed[removed - 1] += " (edited)"
    with pytest.raises(ParticipantEditConflict) as conflict:
        proposal(monkeypatch, "\n\n".join(before), "\n\n".join(saved), "\n\n".join(proposed))
    assert conflict.value.result["saved_text"] == "\n".join(saved[removed - 1:removed + 1])


@pytest.mark.parametrize("proposed", ["T\n\nA2\n\nB\n\nC", "T\n\nA\n\nB\n\nC2"])
def test_restored_paragraph_shows_the_saved_neighbors(monkeypatch, proposed):
    with pytest.raises(ParticipantEditConflict) as conflict:
        proposal(monkeypatch, "T\n\nA\n\nB\n\nC", "T\n\nA\n\nC", proposed)
    assert conflict.value.result["saved_text"] == "A\nC"


@pytest.mark.parametrize("size,gap", [(size, gap) for size in range(3, 8) for gap in range(size + 1)])
@pytest.mark.parametrize("side", ["before", "after"])
def test_separate_adjacent_paragraphs(monkeypatch, size, gap, side):
    before = [f"Para {i + 1}" for i in range(size)]
    saved = before[:gap] + ["User para"] + before[gap:]
    proposed = saved.copy()
    proposed.insert(gap if side == "before" else gap + 1, "New para")
    proposal(monkeypatch, "\n\n".join(before), "\n\n".join(saved), "\n\n".join(proposed))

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

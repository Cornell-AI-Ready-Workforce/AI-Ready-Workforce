"""Protect manual revisions between a turn's request and its proposed save."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from app.services.ai_assistant_tools import AssistantChangesetCompileError
from app.services.assistant_changeset_errors import participant_edit_conflict_result
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.edit_units import EditUnit, edit_units
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError
from app.services.candidate_workspace_turn.events import _event_position


class ParticipantEditConflict(AssistantChangesetCompileError):
    def __init__(self, path: str, text: str, *, removal: bool, user_diff: str) -> None:
        # Only the code may enter exception messages and event payloads.
        result = participant_edit_conflict_result(path, text, removal=removal, user_diff=user_diff)
        super().__init__("saved_edit_conflict", result=result)


def _ranks(positions: Iterable[int]) -> list[int]:
    """Length of the longest increasing chain ending at each position, excluding itself."""
    tails: list[int] = []
    ranks = []
    for position in positions:
        rank = bisect_left(tails, position)
        if rank == len(tails):
            tails.append(position)
        else:
            tails[rank] = position
        ranks.append(rank)
    return ranks


def _anchors(before: list[EditUnit], after: list[EditUnit]) -> Iterator[tuple[int, int]]:
    """Align unchanged runs on both sides of a move without guessing between ties."""
    # Pair equal occurrences in order only if every copy has a counterpart.
    # Otherwise their neighbors must locate the insertion or removal.
    positions: dict[EditUnit, list[int]] = defaultdict(list)
    for j in reversed(range(len(after))):
        positions[after[j]].append(j)
    counts = Counter(before)
    shared = {unit: indices for unit, indices in positions.items() if len(indices) == counts[unit]}
    matches = [(i, shared[unit].pop()) for i, unit in enumerate(before) if unit in shared]
    if all(matches[i - 1][1] < matches[i][1] for i in range(1, len(matches))):
        yield from matches
    else:
        # A pair belongs to every longest alignment if it can be on one
        # and no other pair can occupy its rank. A swap leaves both sides
        # ambiguous, whereas one line crossing a long run leaves the run intact.
        prefix = _ranks(j for _, j in matches)
        suffix = _ranks(-j for _, j in reversed(matches))
        longest = max(prefix)
        possible = [i for i, rank in enumerate(prefix) if rank + suffix[-1 - i] == longest]
        alternatives = Counter(prefix[i] for i in possible)
        for i in possible:
            if alternatives[prefix[i]] == 1:
                yield matches[i]
    yield len(before), len(after)


def _changes(
    before: list[EditUnit], after: list[EditUnit], *, protected: Iterable[tuple[range, range]] = (),
) -> Iterator[tuple[range, range]]:
    """Yield the old and new extents of each change, in document order."""
    edges = {p for _, span in protected for p in (span.start, span.stop)}
    start = left = 0
    for end, right in _anchors(before, after):
        width, size = end - start, right - left
        if width or size:
            common = min(width, size)
            prefix = suffix = 0
            while prefix < common and before[start + prefix] == after[left + prefix]:
                prefix += 1
            while suffix < common and before[end - suffix - 1] == after[right - suffix - 1]:
                suffix += 1
            if prefix + suffix > common and width != size:
                # Prefer a saved boundary when either side of a separator fits.
                if all(unit.separator for unit in before[start + common - suffix:start + prefix]):
                    if size > width and end - suffix in edges:
                        prefix = common - suffix
                    suffix = common - prefix
                else:
                    prefix, suffix = common - suffix, common - prefix
            if prefix < width or prefix < size:
                yield range(start + prefix, end - suffix), range(left + prefix, right - suffix)
        start, left = end + 1, right + 1


@dataclass
class ParticipantEdits:
    original: list[EditUnit]
    current: list[EditUnit]
    changes: list[tuple[range, range]]

    def diff(self, path: str) -> str:
        """Show the same line or element ranges that the guard compares."""
        lines = [f"--- {path}", f"+++ {path}"]
        for old, new in self.changes:
            lines.append("@@")
            for prefix, units, span in (("-", self.original, old), ("+", self.current, new)):
                for i in span:
                    lines.extend(prefix + line for line in units[i].text.split("\n"))
        return "\n".join(lines)


def _include_write(base: list[EditUnit], prior: list[EditUnit], written: list[EditUnit]) -> None:
    """Replay a disjoint Assistant write on the baseline, retaining earlier manual edits in the diff."""
    manual = list(_changes(base, prior))
    edits = list(_changes(prior, written, protected=manual))
    if any(_overlaps((new for _, new in manual), iter(edits))):
        return
    # Map back through preceding saves. Right-to-left keeps earlier offsets valid.
    for old, new in reversed(edits):
        while manual and manual[-1][1].stop > old.start:
            manual.pop()
        offset = manual[-1][0].stop - manual[-1][1].stop if manual else 0
        base[old.start + offset:old.stop + offset] = written[new.start:new.stop]


def participant_edits(
    revisions: list[dict[str, Any]], request_position: int, positions: dict[str, int],
) -> ParticipantEdits | None:
    """Keep net manual changes across retries of an earlier request."""
    # The save and its event commit together. A save absent from the initial
    # event snapshot arrived after the request. Revision one is the starting file.
    for i in range(1, len(revisions)):
        revision = revisions[i]
        position = positions.get(revision["revision_id"])
        if revision["created_by_actor"] == "candidate" and (position is None or position > request_position):
            before, after = revisions[i - 1]["content"], revisions[-1]["content"]
            original, current = edit_units(before), edit_units(after)
            for j in range(i + 1, len(revisions)):
                if revisions[j]["created_by_actor"] != "candidate":
                    prior = edit_units(revisions[j - 1]["content"])
                    _include_write(original, prior, edit_units(revisions[j]["content"]))
            changes = [] if original == current else list(_changes(original, current))
            return ParticipantEdits(original, current, changes) if changes else None
    return None


def _overlaps(
    saved: Iterator[range], proposed: Iterator[tuple[range, range]], current: list[EditUnit] | None = None,
) -> Iterator[tuple[range, range]]:
    """Walk both sets of changes in saved-file coordinates."""
    user = next(saved, None)
    change = next(proposed, None)
    while user is not None and change is not None:
        edit, replacement = change
        overlaps = user.start < edit.stop and edit.start < user.stop
        # A growing proposal can absorb an insertion on the other side of a shared separator.
        if not user and len(replacement) > len(edit):
            between = range(edit.stop, user.start) if edit.stop <= user.start else range(user.start, edit.start)
            overlaps = not between or (current is not None and all(current[i].separator for i in between))
        if overlaps:
            yield user, edit
        if user.stop <= edit.stop:
            user = next(saved, None)
        else:
            change = next(proposed, None)


def event_positions(events: list[dict[str, Any]]) -> dict[str, int]:
    positions = {}
    for event in events:
        payload = event["payload"]
        if event["event_type"] == "workspace_message_appended":
            positions[payload["message_id"]] = _event_position(event)
        elif event["event_type"] in {"artifact_revision_saved", "artifact_revision_restored"}:
            positions[payload["revision_id"]] = _event_position(event)
        elif event["event_type"] == "changeset_applied":
            try:
                for revision in payload["revisions"]:
                    positions[revision["revision_id"]] = _event_position(event)
            except (KeyError, TypeError) as exc:
                raise CandidateWorkspaceAssistantTurnError("assistant_turn_state_malformed") from exc
    return positions


def check_participant_edits(
    request: dict[str, Any],
    operations: tuple[dict[str, Any], ...],
    positions: dict[str, int],
) -> None:
    session_id = request["session_id"]
    for operation in operations:
        if operation["operation_type"] != "update_artifact":
            continue
        # The compiler verified this base. If it predates the request there
        # are no later edits on it. The atomic apply still rejects a stale base.
        base = positions.get(operation["base_revision_id"])
        if base is not None and base < positions[request["message_id"]]:
            continue
        revisions = workspace_service.list_revisions(operation["target_artifact_id"], session_id=session_id)
        head = revisions[-1]
        if head["revision_id"] != operation["base_revision_id"]:
            # A race after compilation belongs to the atomic apply's stale-base check.
            return
        participant = participant_edits(revisions, positions[request["message_id"]], positions)
        if participant is None:
            continue
        current = participant.current
        saved = (new for _, new in participant.changes)
        proposed = edit_units(operation["operation_payload"]["content"])
        edits = _changes(current, proposed, protected=participant.changes)
        touched: set[int] = set()
        removal = None
        for user, edit in _overlaps(saved, edits, current):
            if removal is None:
                removal = not user
            if not user:
                for side in (range(user.start - 1, -1, -1), range(user.start, len(current))):
                    neighbor = next((i for i in side if not current[i].structural and not current[i].separator), None)
                    if neighbor is not None:
                        touched.add(neighbor)
                continue
            start, end = max(user.start, edit.start), min(user.stop, edit.stop)
            if start == end:
                # At a point, return the two neighbors that still exist.
                start, end = max(0, start - 1), min(len(current), end + 1)
            touched.update(range(start, end))
        if removal is not None:
            path = operation["operation_payload"]["metadata"]["path"]
            text = "\n".join(current[i].indent + current[i].text for i in sorted(touched))
            raise ParticipantEditConflict(path, text, removal=removal, user_diff=participant.diff(path))

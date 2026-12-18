"""Protect manual revisions between a turn's request and its proposed save."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from app.services.ai_assistant_tools import AssistantChangesetCompileError
from app.services.assistant_changeset_errors import participant_edit_conflict_result
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn.edit_units import EditUnit, edit_units
from app.services.candidate_workspace_turn.errors import CandidateWorkspaceAssistantTurnError
from app.services.candidate_workspace_turn.events import _event_position


class ParticipantEditConflict(AssistantChangesetCompileError):
    def __init__(self, path: str, text: str, *, removal: bool) -> None:
        # Only the code may enter exception messages and event payloads.
        super().__init__("saved_edit_conflict")
        self.result = participant_edit_conflict_result(path, text, removal=removal)


def _anchors(before: list[EditUnit], after: list[EditUnit]) -> Iterator[tuple[int, int]]:
    """Align substitutions by position unless a stable element anchors the span."""
    same_size = len(before) == len(after)
    counts = Counter(before)
    counts_after = Counter(after)
    index = {unit: i for i, unit in enumerate(after)
             if counts_after[unit] == counts[unit] == 1 and (not same_size or unit.element_id)}
    matches = [(i, index[unit]) for i, unit in enumerate(before) if unit in index]
    # Ignore crossing pairs instead of guessing which of them moved.
    increasing = set()
    limit = len(after)
    for _, j in reversed(matches):
        if j < limit:
            increasing.add(j)
            limit = j
    last = -1
    for i, j in matches:
        if last < j and j in increasing:
            yield i, j
        last = max(last, j)
    yield len(before), len(after)


def _spans(before: list[EditUnit], after: list[EditUnit]) -> Iterator[tuple[str, int, int, int, int]]:
    """Linear alignment. A repeated unit cannot pull a substitution away from its position."""
    start = left = 0
    for end, right in _anchors(before, after):
        width, size = end - start, right - left
        if width == size:
            offset = left - start
            for same, run in groupby(range(start, end), lambda i: before[i] == after[i + offset]):
                length = sum(1 for _ in run)
                yield "equal" if same else "replace", start, start + length, left, left + length
                start, left = start + length, left + length
        else:
            common = min(width, size)
            prefix = suffix = 0
            while prefix < common and before[start + prefix] == after[left + prefix]:
                prefix += 1
            while suffix < common and before[end - suffix - 1] == after[right - suffix - 1]:
                suffix += 1
            # Overlap means several positions could have received the same insertion
            # or deletion. Keep the whole ambiguous interval rather than choosing one.
            kind = "replace"
            if prefix + suffix >= common:
                kind = "insert" if size > width else "delete"
                prefix, suffix = common - suffix, common - prefix
            if prefix:
                yield "equal", start, start + prefix, left, left + prefix
            yield kind, start + prefix, end - suffix, left + prefix, right - suffix
            if suffix:
                yield "equal", end - suffix, end, right - suffix, right
        if end < len(before):
            yield "equal", end, end + 1, right, right + 1
        start, left = end + 1, right + 1


@dataclass
class _Protection:
    units: set[int] = field(default_factory=set)
    original: list[EditUnit] = field(default_factory=list)
    # A run of duplicates can put the same removal at several gaps. Share its
    # text across those positions, keeping independent removals separate.
    gaps: dict[int, set[frozenset[str]]] = field(default_factory=dict)
    removed_ids: set[str] = field(default_factory=set)
    replaced: set[EditUnit] = field(default_factory=set)

    def conflicts(self, current: list[EditUnit], proposed: list[EditUnit], touched: set[int]) -> set[int]:
        if not touched and not self.replaced:
            return touched
        before = Counter(current)
        after = Counter(proposed)
        # Restoring the old value can undo a correction even when the
        # proposal inserts a line and the new value shifts intact.
        if any(after[line] > before[line] for line in self.replaced):
            return touched | {i for i in self.units if i >= len(proposed) or current[i] != proposed[i]}
        if not touched:
            return touched

        # A reordering can itself be the participant's change. Only new,
        # unambiguous text can move without losing that change.
        unique = {line for line, n in before.items()
                  if n == 1 and after[line] == 1 and not line.element_id and line.text.strip()}
        unique.difference_update(self.original)
        kept = {i for i in touched if current[i] in unique}
        ambiguous = {i for i in self.units if 0 < i < len(current) - 1
                     and not current[i].element_id
                     and (before[current[i]] > 1 or not current[i].text.strip())}
        if ambiguous:
            # A blank or repeated line can move with both neighbors as a
            # unique block. A lone copy elsewhere is insufficient evidence.
            blocks = Counter(zip(current, current[1:], current[2:]))
            moved = Counter(zip(proposed, proposed[1:], proposed[2:]))
            original = set(zip(self.original, self.original[1:], self.original[2:]))
            for i in ambiguous:
                block = (current[i - 1], current[i], current[i + 1])
                if block not in original and blocks[block] == moved[block] == 1:
                    # Adjacent equal copies can be the same insertion.
                    kept.update(j for j in range(i - 1, i + 2) if current[j] == current[i])
        return touched - kept

    def restored_gaps(self, start: int, end: int, added: set[str]) -> set[int]:
        """Compare once per removal even if it has many possible positions."""
        positions = range(start, end + 1)
        removed = {old for i in positions for old in self.gaps.get(i, ())}
        restored = {old for old in removed if not old.isdisjoint(added)}
        return {i for i in positions if not restored.isdisjoint(self.gaps.get(i, ()))}


def _protected_units(
    revisions: list[dict[str, Any]],
    request: dict[str, Any],
    positions: dict[str, int],
) -> tuple[_Protection, list[EditUnit]]:
    """Track indices and deletion gaps. Reuse each parsed revision for the next comparison."""
    request_position = positions[request["message_id"]]
    protected = _Protection()
    current: list[EditUnit] | None = None
    # Participants can save or restore an existing file. Revision one is the base.
    for index in range(1, len(revisions)):
        revision = revisions[index]
        position = positions.get(revision["revision_id"])
        # A participant save and its event commit together. A save absent from
        # the turn's initial snapshot arrived after the request in that snapshot.
        manual = revision["created_by_actor"] == "candidate" and (
            position is None or position > request_position
        )
        if not manual and current is None:
            continue

        before = current if current is not None else edit_units(revisions[index - 1]["content"])
        if current is None:
            protected.original = before
        after = edit_units(revision["content"])
        if manual:
            protected.removed_ids.update(unit.element_id for unit in before if unit.element_id)
        protected.removed_ids.difference_update(unit.element_id for unit in after if unit.element_id)
        units: set[int] = set()
        gaps: dict[int, set[frozenset[str]]] = defaultdict(set)
        for tag, start, end, left, right in _spans(before, after):
            for i in range(start, end + 1):
                if i in protected.gaps:
                    gaps[left + min(i - start, right - left)].update(protected.gaps[i])
                    if tag == "insert":
                        # A repeated insertion could be on either side of this gap.
                        gaps[right - end + i].update(protected.gaps[i])
            if tag == "equal":
                units.update(i + left - start for i in range(start, end) if i in protected.units)
                continue

            if tag in ("insert", "delete") and any(i in protected.units for i in range(start, end)):
                units.update(range(left, right))
            if manual:
                if tag == "replace":
                    protected.replaced.update(line for line in before[start:end]
                                              if not line.element_id and line.text.strip())
                if tag != "delete":
                    units.update(range(left, right))
                if right - left < end - start or (
                    tag == "replace" and not any(unit.text.strip() for unit in after[left:right])
                ):
                    removed = frozenset(unit.text.strip() for unit in before[start:end] if unit.text.strip())
                    for i in range(left, right + 1):
                        gaps[i].add(removed)
        protected.units, protected.gaps = units, gaps
        current = after
    return protected, current or []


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
        protected, current = _protected_units(revisions, request, positions)
        if not (protected.units or protected.gaps or protected.removed_ids):
            continue
        proposed = edit_units(operation["operation_payload"]["content"])
        touched: set[int] = set()
        removals: set[int] = set()
        for tag, start, end, left, right in _spans(current, proposed):
            if tag == "equal":
                continue
            if tag != "insert":
                touched.update(i for i in range(start, end) if i in protected.units)
            if protected.removed_ids and any(unit.element_id in protected.removed_ids for unit in proposed[left:right]):
                removals.add(start)
            if right - left > end - start:
                removals.update(i for i in range(start, end + 1) if i in protected.gaps)
            elif tag == "replace" and start in protected.gaps and end in protected.gaps and not any(
                unit.text.strip() for unit in current[start:end]
            ):
                # Filling a blank left by a deletion restores text at the removal.
                removals.update((start, end))
            elif tag == "replace" and protected.gaps:
                added = {unit.text.strip() for unit in proposed[left:right]}
                removals.update(protected.restored_gaps(start, end, added))
        touched = protected.conflicts(current, proposed, touched)
        if touched or removals:
            # The gap at index i comes before unit i. Context never decides the message.
            removal = bool(removals) and (not touched or min(removals) <= min(touched))
            for gap in removals:
                touched.update(range(max(0, gap - 1), min(len(current), gap + 1)))
            path = operation["operation_payload"]["metadata"]["path"]
            text = "\n".join(current[i].indent + current[i].text for i in sorted(touched))
            raise ParticipantEditConflict(path, text, removal=removal)

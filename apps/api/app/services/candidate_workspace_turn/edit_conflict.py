"""Protect manual revisions between a turn's request and its proposed save."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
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
        super().__init__("saved_edit_conflict", result=participant_edit_conflict_result(path, text, removal=removal))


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


def _spans(before: list[EditUnit], after: list[EditUnit]) -> Iterator[tuple[str, int, int, int, int]]:
    """Match the common ends of each unanchored interval."""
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
            # Overlap means several positions could have received the same insertion
            # or deletion. Keep the whole ambiguous interval rather than choosing one.
            kind = "replace"
            if prefix + suffix >= common and width != size:
                kind = "insert" if size > width else "delete"
                prefix, suffix = common - suffix, common - prefix
            if prefix:
                yield "equal", start, start + prefix, left, left + prefix
            if prefix < width or prefix < size:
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
    replaced: dict[int, frozenset[EditUnit]] = field(default_factory=dict)

    def restored_corrections(self, positions: range, added: set[EditUnit]) -> set[int]:
        """Only the correction that lost this value can be reversed by its return."""
        affected = {i: self.replaced[i] for i in positions if i in self.replaced}
        restored = {old for old in set(affected.values()) if not old.isdisjoint(added)}
        return {i for i, old in affected.items() if old in restored}

    def conflicts(self, current: list[EditUnit], proposed: list[EditUnit], touched: set[int]) -> set[int]:
        if not touched and not self.replaced:
            return touched
        before = Counter(current)
        after = Counter(proposed)
        # A surviving placeholder can be repeated elsewhere. A vanished
        # value returning as its correction moves is a restoration.
        shifted = {i for i in self.restored_corrections(range(len(current)), after.keys() - before.keys())
                   if i >= len(proposed) or current[i] != proposed[i]}
        if not touched:
            return shifted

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
        return shifted | (touched - kept)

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
        replaced: dict[int, frozenset[EditUnit]] = {}
        lost = None
        for tag, start, end, left, right in _spans(before, after):
            for i in range(start, end + 1):
                if i in protected.gaps:
                    gaps[left + min(i - start, right - left)].update(protected.gaps[i])
                    if tag == "insert":
                        # A repeated insertion could be on either side of this gap.
                        gaps[right - end + i].update(protected.gaps[i])
            if tag == "equal":
                for i in range(start, end):
                    if i in protected.units:
                        units.add(i + left - start)
                    if i in protected.replaced:
                        replaced[i + left - start] = protected.replaced[i]
                continue

            if tag in ("insert", "delete") and any(i in protected.units for i in range(start, end)):
                units.update(range(left, right))
            if manual:
                if tag == "replace":
                    old = {line for line in before[start:end] if not line.element_id and line.text.strip()}
                    for prior in {protected.replaced[i] for i in range(start, end) if i in protected.replaced}:
                        old.update(prior)
                    if old:
                        replaced.update(dict.fromkeys(range(left, right), frozenset(old)))
                if tag != "delete":
                    units.update(range(left, right))
                if right - left < end - start or (
                    tag == "replace" and not any(unit.text.strip() for unit in after[left:right])
                ):
                    # A moved line is protected at its destination. Its old
                    # position is a deletion only if a copy actually vanished.
                    if lost is None:
                        lost = Counter(before) - Counter(after)
                    missing = [unit for unit in before[start:end] if unit in lost]
                    if not missing:
                        continue
                    removed = frozenset(unit.content for unit in missing if unit.content)
                    for i in range(left, right + 1):
                        gaps[i].add(removed)
        protected.units, protected.gaps, protected.replaced = units, gaps, replaced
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
        restored_ids: set[int] = set()
        inserted: set[str] = set()
        reverted: set[int] = set()
        for tag, start, end, left, right in _spans(current, proposed):
            if tag == "equal":
                continue
            if tag != "insert":
                touched.update(i for i in range(start, end) if i in protected.units)
            if tag == "replace" and protected.replaced:
                reverted.update(protected.restored_corrections(range(start, end), set(proposed[left:right])))
            elif tag == "insert" and start in protected.replaced and proposed[left] in protected.replaced[start]:
                # Inserting the old date before its correction can move the
                # correction under a new item without touching its text.
                reverted.add(start)
            if protected.removed_ids and any(unit.element_id in protected.removed_ids for unit in proposed[left:right]):
                restored_ids.add(start)
            if right - left > end - start:
                removals.update(i for i in range(start, end + 1) if i in protected.gaps)
                if protected.gaps:
                    inserted.update(unit.content for unit in proposed[left:right] if unit.content)
            elif tag == "replace" and start in protected.gaps and end in protected.gaps and not any(
                unit.text.strip() for unit in current[start:end]
            ):
                # Filling a blank left by a deletion restores text at the removal.
                removals.update((start, end))
            elif tag == "replace" and protected.gaps:
                added = {unit.content for unit in proposed[left:right]}
                removals.update(protected.restored_gaps(start, end, added))
        if inserted and not removals:
            # An insertion anywhere can restore the last copy, even with a
            # new HTML ID. Show the saved neighbors at the original deletion.
            inserted.difference_update(unit.content for unit in current)
            if inserted:
                removals.update(protected.restored_gaps(0, len(current), inserted))
        removals = removals or restored_ids
        touched = protected.conflicts(current, proposed, touched) | reverted
        if touched or removals:
            # The gap at index i comes before unit i. Context never decides the message.
            removal = bool(removals) and (not touched or min(removals) <= min(touched))
            for gap in removals:
                touched.update(range(max(0, gap - 1), min(len(current), gap + 1)))
            path = operation["operation_payload"]["metadata"]["path"]
            text = "\n".join(current[i].indent + current[i].text for i in sorted(touched))
            raise ParticipantEditConflict(path, text, removal=removal)

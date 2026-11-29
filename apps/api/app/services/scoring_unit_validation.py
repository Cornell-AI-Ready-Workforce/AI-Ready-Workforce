"""Binding, protected-source identity and per-attempt deliverable checks for scoring units."""

from collections import Counter
from collections.abc import Mapping, Sequence

from aiw_scoring.engine_api import (BindingResolutionError, ResolvedBinding, check_facts,
                                    facts_overlay, resolve_binding, source_title, validate_derivation_facts)

from app.schemas.source_packs import SourcePackMaterial
from app.schemas.task_families import TaskFamilyFlowConfig
from app.services.deliverable_roles import deliverable_slots

class ScoringUnitError(ValueError):
    """A unit or binding the live scorer cannot score; the message starts with its code."""

    @property
    def code(self) -> str:
        return str(self).partition(':')[0]


def check_binding(resolved: ResolvedBinding, flow: TaskFamilyFlowConfig,
                  materials: Mapping[str, Sequence[SourcePackMaterial]], *, source_label: str) -> None:
    reference = flow.scoring_binding
    if reference is None or (reference.id, reference.binding_sha256, reference.facts_sha256) != (
            resolved.binding_id, resolved.binding_sha256, resolved.facts_sha256):
        raise ScoringUnitError('scoring_binding_reference_mismatch')
    try:
        resolve_binding(reference.id, binding_sha256=reference.binding_sha256, facts_sha256=reference.facts_sha256)
    except BindingResolutionError as exc:
        if str(exc) != 'scoring_binding_unknown':
            from app.services.recovery_day_v3 import recovery_day_v3_pins

            pins = recovery_day_v3_pins()
            if (reference.id, reference.binding_sha256, reference.facts_sha256) != (
                    'study1', pins['binding_sha256'], pins['facts_sha256']):
                raise ScoringUnitError('scoring_binding_id_reserved') from None
    if sorted(resolved.facts) != list(range(1, len(flow.attempts) + 1)):
        raise ScoringUnitError('scoring_binding_tasks_mismatch')
    from app.services.source_pack_workspace import _material_workspace_title

    roles = flow.deliverable_roles or {}
    if not roles:
        raise ScoringUnitError('scoring_deliverable_roles_required')
    for task, attempt in enumerate(flow.attempts, start=1):
        effective = check_facts(resolved.rubric, task, resolved.facts[task], facts_overlay(resolved.binding))
        # The score job runs the same check on every session; refuse here so a bad gap id never ships.
        try:
            validate_derivation_facts(resolved.rubric, effective)
        except ValueError as exc:
            raise ScoringUnitError(f'scoring_{exc}:{attempt.key}') from None
        visible = [row for row in materials.get(attempt.key, ()) if row.metadata.get('candidate_visible') is True]
        slots = deliverable_slots(visible)
        source_counts = Counter(source_title(_material_workspace_title(row)) for row in visible
                                if not row.metadata.get('ai_draft'))
        sources = {row['id']: source_title(str(row.get('title', ''))) for row in effective['sources']}
        for index, entry in enumerate(effective.get('must_not_share', ())):
            for source_index, source_id in enumerate(entry.get('source_ids', ())):
                if source_counts[sources[source_id]] != 1:
                    raise ScoringUnitError(
                        f'scoring_protected_source_match_count:{attempt.key}:'
                        f'must_not_share[{index}].source_ids[{source_index}]')
            if 'deliverables' in entry and not set(entry['deliverables']) <= slots:
                raise ScoringUnitError(
                    f'scoring_must_not_share_deliverable_unknown:{attempt.key}:must_not_share[{index}].deliverables')
        for row in visible:
            slot = row.metadata.get('deliverable')
            if isinstance(slot, str) and slot.strip() and slot not in roles:
                raise ScoringUnitError(f'scoring_deliverable_roles_required:{attempt.key}')
        # The score job's cards evidence reads each facts source from the session's source files.
        titles = {source_title(_material_workspace_title(row)) for row in visible
                  if not row.metadata.get('ai_draft')}
        for index, source in enumerate(resolved.facts[task]['sources']):
            if source_title(str(source.get('title', ''))) not in titles:
                raise ScoringUnitError(f'scoring_facts_source_unknown:{attempt.key}:sources[{index}]')
    label = resolved.binding.specification.get('primary_source_label', source_label)
    if (flow.primary_source_label or '').casefold() != label.casefold():
        raise ScoringUnitError('scoring_primary_source_label_mismatch')


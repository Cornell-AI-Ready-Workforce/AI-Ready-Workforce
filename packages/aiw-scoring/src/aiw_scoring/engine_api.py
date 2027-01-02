"""The engine surface for apps/api: score one session from its platform records.

apps/api imports only these names; tests/test_engine_api.py pins them and their
signatures. load_package_binding reads a scenario binding and load_package_rubric
reads the generic rubric, its base and tier files and the steps_v6 prompts from the
installed package, so no repository checkout is needed. The caller passes the bytes
of every pin outside the package (today the 2 approved facts sheets of the scenario).
facts_overlay returns the binding's facts overlay. session_dimension_order gives the
dimension order of a new session (L494). score_session takes the session's scenario id
from the caller and refuses one that is not the binding scenario_id. It scores the 4
dimensions at the same time (max_workers, default 4), so the Transport must be thread-safe.
prepare_session gives the packet and context that score_session scores, from the effective
facts, with no model call and no check; every reader that rebuilds a scored packet calls it.
resolve_binding turns a flow_config.scoring_binding reference into the shipped binding,
its bound rubric and its facts sheets after the reference's sha256 pins match.
compile_unit turns the files of a scenario's scoring unit into the same ResolvedBinding;
it raises RubricError for every refusal. unit_sha256 gives the sha256 of a unit's
canonical JSON. unit_pins gives the 6 sha256 pins of a resolved binding, and
version_pins those of the Recovery Day unit the package ships; entry_sha256
gives the sha256 of one score-version entry; the score-version import checks both.
item_names and session_entry build the entry of a live score from its cells, and
write_cards writes the card writer B cards of one scored session with the step questions
the caller passes; step_questions gives the package question of each engine step, and
label_lists the card list tokens over a task's deliverable labels.
step_tiers gives the dimension and rubric tier of each step, in rubric order. final_reads
gives the acts behind the steps dil_6 and dil_7 that the feedback chat shows as
final_review. source_title gives the title that matches a workspace source file to a facts
source. feedback_sources marks protected files for the post-task feedback readers.
feedback_protection binds the local protected_match check to a task.
feedback_step_constraints gives the card and chat readers the same step boundaries.
feedback_edit_words identifies additions. feedback_edit_evidence also supplies
retained phrases for local quote validation in feedback chat.
effective_sha256 hashes a task's effective facts after the overlay fills missing fields.
read_json parses JSON and rejects duplicate keys and non-finite numbers.
library_choice_for builds the library snapshot pin and chosen item hashes for a compiled unit.
render_prompt joins the rules, the evidence as compact JSON and the task into one prompt; the
feedback assistant calls it, so its evidence has the same format as the card writer's.
"""

from aiw_scoring.binding_resolution import (
    BindingResolutionError,
    ResolvedBinding,
    resolve_binding,
)
from aiw_scoring.cards_b import CardsPayload, write_cards
from aiw_scoring.cards_b_data import affected_files
from aiw_scoring.cards_b_diff import feedback_edit_evidence, feedback_edit_words
from aiw_scoring.cards_b_prompts import CardsError, label_lists, render_prompt, step_questions
from aiw_scoring.cards_b_select import HAND_EDIT_STEPS
from aiw_scoring.engine_facts import effective_sha256
from aiw_scoring.engine_final_reads import final_reads
from aiw_scoring.engine_packet import SessionRecords, Task1Context
from aiw_scoring.engine_runner import Response, Transport, TransportError
from aiw_scoring.engine_score import (
    SessionScore,
    check_facts,
    facts_overlay,
    prepare_session,
    score_session,
    session_dimension_order,
)
from aiw_scoring.evidence_derivation import validate_derivation_facts
from aiw_scoring.feedback_constraints import feedback_step_constraints
from aiw_scoring.judge_checkpoint import (
    card_assets_digest,
    checkpoint_digest,
    project_dimension,
    restore_dimension,
)
from aiw_scoring.library_judged import judged_item_titles
from aiw_scoring.library_runtime import LIBRARY_SNAPSHOT_PATH
from aiw_scoring.library_selection import library_choice_for
from aiw_scoring.protected_content import (
    feedback_protection,
    feedback_sources,
    protected_match,
    source_title,
)
from aiw_scoring.rubric import RubricError, load_package_rubric, read_json
from aiw_scoring.scenario_binding import load_package_binding
from aiw_scoring.score_versions_chunks import (
    ScoreVersionRefusal,
    item_names,
    session_entry,
    step_tiers,
)
from aiw_scoring.unit import ENGINE_RUBRICS, compile_unit, unit_sha256
from aiw_scoring.version_pins import entry_sha256, recovery_day_v2_pins, unit_pins, version_pins

__all__ = (
    'BindingResolutionError',
    'CardsError',
    'CardsPayload',
    'ENGINE_RUBRICS',
    'HAND_EDIT_STEPS',
    'LIBRARY_SNAPSHOT_PATH',
    'ResolvedBinding',
    'Response',
    'RubricError',
    'ScoreVersionRefusal',
    'SessionRecords',
    'SessionScore',
    'Task1Context',
    'Transport',
    'TransportError',
    'affected_files',
    'card_assets_digest',
    'check_facts',
    'checkpoint_digest',
    'compile_unit',
    'effective_sha256',
    'entry_sha256',
    'facts_overlay',
    'feedback_edit_evidence',
    'feedback_edit_words',
    'feedback_protection',
    'feedback_sources',
    'feedback_step_constraints',
    'final_reads',
    'item_names',
    'judged_item_titles',
    'label_lists',
    'library_choice_for',
    'load_package_binding',
    'load_package_rubric',
    'prepare_session',
    'project_dimension',
    'protected_match',
    'read_json',
    'recovery_day_v2_pins',
    'render_prompt',
    'resolve_binding',
    'restore_dimension',
    'score_session',
    'session_dimension_order',
    'session_entry',
    'source_title',
    'step_questions',
    'step_tiers',
    'unit_pins',
    'unit_sha256',
    'validate_derivation_facts',
    'version_pins',
    'write_cards',
)

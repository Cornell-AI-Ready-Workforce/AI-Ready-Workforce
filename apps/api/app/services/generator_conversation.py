from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import unicodedata
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert

from app.core.security import UserContext
from app.db.router import get_session_for_current_tenant
from app.models.instruments import (
    BusinessContextPackModel,
    GeneratorConversationModel,
    GeneratorIdempotencyLedgerModel,
)
from app.schemas.intake import (
    BusinessContextPack,
    DefaultAppliedFieldProvenance,
    DerivedFromSlotFieldProvenance,
    GeneratorConversation,
    GeneratorConversationTurn,
    GeneratorConversationTurnCreate,
    GeneratorNextQuestion,
    GeneratorQuestionOption,
    GeneratorSlotState,
    OperatorFieldProvenance,
    PastedDocument,
    PastedDocumentProvenance,
)
from app.repositories.audit import audit

REQUIRED_SLOT_KEYS = ("role_focus", "core_task_description")
SLOT_DISPLAY_NAMES = {
    "role_focus": "role focus",
    "core_task_description": "core task",
}
TURN_LIMIT = 200
CONVERSATION_TURN_OPERATION = "conversation_turn"
# ? DD-15 requires actionable mismatch detail but does not ratify a literal.
IDEMPOTENCY_CONFLICT_DETAIL = "Idempotency key was already used for a different conversation or request."
# ? G-1 defines the collecting/summarized lifecycle but not this conflict copy.
SUMMARIZED_TURN_CONFLICT_DETAIL = (
    "Cannot add a turn: this conversation has already been summarized. Start a new conversation instead."
)
QUESTION_CONFIGS = {
    "role_focus": {
        "question_id": "role_focus",
        "prompt": "What kind of work is this role?",
        "options": [
            {
                "option_id": "intake_and_routing",
                "label": "Intake and routing",
                "value": "Intake and routing",
            },
            {
                "option_id": "records_and_data_quality",
                "label": "Records and data quality",
                "value": "Records and data quality",
            },
            {
                "option_id": "request_triage_and_support",
                "label": "Request triage and support",
                "value": "Request triage and support",
            },
            {
                "option_id": "external_research_and_shortlisting",
                "label": "External research and shortlisting",
                "value": "External research and shortlisting",
            },
            {
                "option_id": "matching_and_recommendation",
                "label": "Matching and recommendation",
                "value": "Matching and recommendation",
            },
            {
                "option_id": "outreach_and_communications",
                "label": "Outreach and communications",
                "value": "Outreach and communications",
            },
        ],
        "default_option_id": "request_triage_and_support",
    },
    "core_task_description": {
        "question_id": "core_task_description",
        "prompt": "What does this person decide in their core task?",
        "options": [
            {
                "option_id": "route_incoming_requests",
                "label": "Route incoming requests",
                "value": ("Decide where each incoming request goes and what has to be confirmed before it moves."),
            },
            {
                "option_id": "verify_intake_facts",
                "label": "Verify intake facts",
                "value": (
                    "Decide whether a submitted intake is complete enough to "
                    "move forward, and name what is missing or contradictory."
                ),
            },
            {
                "option_id": "reconcile_conflicting_records",
                "label": "Reconcile conflicting records",
                "value": ("Decide which source records are trustworthy enough to use and which need confirmation."),
            },
            {
                "option_id": "shortlist_from_sources",
                "label": "Shortlist from sources",
                "value": (
                    "Decide which few candidates from the source set should "
                    "advance, and what evidence qualifies each one."
                ),
            },
            {
                "option_id": "draft_outbound_message",
                "label": "Draft an outbound message",
                "value": (
                    "Decide who should be contacted and prepare the message, "
                    "keeping every claim supported by the sources."
                ),
            },
            {
                "option_id": "sequence_the_work",
                "label": "Sequence the work",
                "value": ("Decide what has to happen first, then hand off the rest with the open questions named."),
            },
        ],
        "default_option_id": "route_incoming_requests",
    },
}


class GeneratorConversationNotFoundError(LookupError):
    pass


class GeneratorConversationConflictError(RuntimeError):
    pass


class GeneratorConversationIdempotencyConflictError(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_for_fingerprint(value):
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, list):
        return [_normalize_for_fingerprint(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalize_for_fingerprint(value[key]) for key in sorted(value)}
    return value


def _request_fingerprint(
    conversation_id: UUID,
    payload: GeneratorConversationTurnCreate,
) -> str:
    request = {
        "conversation_id": str(conversation_id),
        "body": payload.model_dump(mode="json", exclude_unset=True),
    }
    canonical = json.dumps(
        _normalize_for_fingerprint(request),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


def _ledger_insert_statement(db, *, values: dict):
    dialect_name = db.get_bind().dialect.name
    if dialect_name != "postgresql":  # pragma: no cover - the platform is Postgres-only.
        raise RuntimeError(f"unsupported generator idempotency dialect: {dialect_name}")
    statement = postgres_insert(GeneratorIdempotencyLedgerModel)
    return (
        statement.values(**values)
        .on_conflict_do_nothing(
            index_elements=["tenant_id", "operation", "key"],
        )
        .returning(GeneratorIdempotencyLedgerModel.id)
    )


def _empty_slots() -> dict[str, dict]:
    return {slot_key: GeneratorSlotState().model_dump(mode="json") for slot_key in REQUIRED_SLOT_KEYS}


def _next_question(slots: dict) -> GeneratorNextQuestion | None:
    for slot_key in REQUIRED_SLOT_KEYS:
        slot = GeneratorSlotState.model_validate(slots.get(slot_key, {}))
        if slot.status == "confirmed":
            continue
        config = QUESTION_CONFIGS[slot_key]
        return GeneratorNextQuestion(
            slot_key=slot_key,
            question_id=config["question_id"],
            prompt=config["prompt"],
            options=[
                GeneratorQuestionOption(
                    option_id=option["option_id"],
                    label=option["label"],
                    value=option["value"],
                )
                for option in config["options"]
            ],
            allow_free_text=True,
            free_text_label="Something else",
            free_text_placeholder="Describe it in a sentence.",
            default_option_id=config["default_option_id"],
            default_label="Decide for me",
        )
    return None


def _conversation_from_row(row: GeneratorConversationModel) -> GeneratorConversation:
    return GeneratorConversation(
        id=row.id,
        tenant_id=row.tenant_id,
        created_by=row.created_by,
        business_context_pack_id=row.business_context_pack_id,
        status=row.status,
        turns=row.turns,
        slots=row.slots,
        next_question=_next_question(row.slots),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def validate_pack_field_provenance(pack: BusinessContextPack) -> None:
    expected_paths = {
        "role_focus",
        "core_task_description",
        "job_description",
        *(f"role_context.{key}" for key in pack.role_context),
        *(f"materials_hints[{index}]" for index in range(len(pack.materials_hints))),
        *(f"examples[{index}]" for index in range(len(pack.examples))),
        *(f"constraints.{key}" for key in pack.constraints),
    }
    actual_paths = set(pack.field_provenance)
    if actual_paths != expected_paths:
        missing = sorted(expected_paths - actual_paths)
        unexpected = sorted(actual_paths - expected_paths)
        raise ValueError(
            f"field_provenance paths must exactly match pack values; missing={missing}; unexpected={unexpected}"
        )


def create_conversation(*, tenant_id: str, created_by: str) -> GeneratorConversation:
    now = _now()
    row = GeneratorConversationModel(
        id=str(uuid4()),
        tenant_id=tenant_id,
        created_by=created_by,
        business_context_pack_id=None,
        status="collecting",
        turns=[],
        slots=_empty_slots(),
        created_at=now,
        updated_at=now,
    )
    with get_session_for_current_tenant() as db:
        db.add(row)
        db.commit()
        db.refresh(row)
        return _conversation_from_row(row)


def list_conversations(*, tenant_id: str) -> list[GeneratorConversation]:
    with get_session_for_current_tenant() as db:
        rows = db.scalars(
            select(GeneratorConversationModel)
            .where(GeneratorConversationModel.tenant_id == tenant_id)
            .order_by(GeneratorConversationModel.created_at)
        ).all()
        return [_conversation_from_row(row) for row in rows]


def get_conversation(
    *,
    tenant_id: str,
    conversation_id: UUID,
) -> GeneratorConversation | None:
    with get_session_for_current_tenant() as db:
        row = db.scalar(
            select(GeneratorConversationModel).where(
                GeneratorConversationModel.id == str(conversation_id),
                GeneratorConversationModel.tenant_id == tenant_id,
            )
        )
        return _conversation_from_row(row) if row is not None else None


def append_turn(
    *,
    tenant_id: str,
    conversation_id: UUID,
    payload: GeneratorConversationTurnCreate,
    idempotency_key: str,
) -> GeneratorConversation:
    fingerprint = _request_fingerprint(conversation_id, payload)
    normalized_key = idempotency_key.strip()
    with get_session_for_current_tenant() as db:
        resource_id = db.scalar(
            select(GeneratorConversationModel.id).where(
                GeneratorConversationModel.id == str(conversation_id),
                GeneratorConversationModel.tenant_id == tenant_id,
            )
        )
        if resource_id is None:
            raise GeneratorConversationNotFoundError

        ledger_values = {
            "id": str(uuid4()),
            "tenant_id": tenant_id,
            "operation": CONVERSATION_TURN_OPERATION,
            "key": normalized_key,
            "fingerprint": fingerprint,
            "job_id": None,
            "result_ref": None,
            "created_at": _now(),
        }
        inserted_ledger_id = db.scalar(_ledger_insert_statement(db, values=ledger_values))
        if inserted_ledger_id is None:
            ledger = db.scalar(
                select(GeneratorIdempotencyLedgerModel).where(
                    GeneratorIdempotencyLedgerModel.tenant_id == tenant_id,
                    GeneratorIdempotencyLedgerModel.operation == CONVERSATION_TURN_OPERATION,
                    GeneratorIdempotencyLedgerModel.key == normalized_key,
                )
            )
            if ledger is None:
                raise RuntimeError("generator idempotency conflict row was not readable")
            if ledger.fingerprint != fingerprint:
                raise GeneratorConversationIdempotencyConflictError(IDEMPOTENCY_CONFLICT_DETAIL)
            if ledger.result_ref is None:
                raise RuntimeError("generator idempotency replay has no recorded result")
            replayed_row = db.scalar(
                select(GeneratorConversationModel)
                .where(
                    GeneratorConversationModel.id == str(conversation_id),
                    GeneratorConversationModel.tenant_id == tenant_id,
                )
                .execution_options(populate_existing=True)
            )
            if replayed_row is None:
                raise GeneratorConversationNotFoundError
            return _conversation_from_row(replayed_row)

        row = db.scalar(
            select(GeneratorConversationModel)
            .where(
                GeneratorConversationModel.id == str(conversation_id),
                GeneratorConversationModel.tenant_id == tenant_id,
            )
            .with_for_update()
        )
        if row is None:
            raise GeneratorConversationNotFoundError
        if row.status != "collecting":
            raise GeneratorConversationConflictError(SUMMARIZED_TURN_CONFLICT_DETAIL)

        recorded_at = _now()
        turn_id = uuid4()
        pasted_documents = [
            PastedDocument(
                raw_text=pasted.raw_text,
                provenance=PastedDocumentProvenance(
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                    recorded_at=recorded_at,
                ),
            )
            for pasted in payload.pasted_documents
        ]

        selected_option_id = payload.option_id
        slot_value: str | None = None
        slot_provenance = None
        if payload.slot_key is not None:
            question = QUESTION_CONFIGS[payload.slot_key]
            if payload.use_default:
                selected_option_id = question["default_option_id"]
            if selected_option_id is not None:
                selected_option = next(
                    (option for option in question["options"] if option["option_id"] == selected_option_id),
                    None,
                )
                if selected_option is not None:
                    slot_value = selected_option["value"]
                    if payload.use_default:
                        slot_provenance = DefaultAppliedFieldProvenance(
                            source="default_applied",
                            conversation_id=conversation_id,
                            turn_id=turn_id,
                            option_id=selected_option_id,
                            recorded_at=recorded_at,
                        )
                    else:
                        slot_provenance = OperatorFieldProvenance(
                            source="operator_message",
                            conversation_id=conversation_id,
                            turn_id=turn_id,
                            excerpt=selected_option["label"],
                            recorded_at=recorded_at,
                        )
            elif payload.content.strip():
                slot_value = payload.content
                slot_provenance = OperatorFieldProvenance(
                    source="operator_message",
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                    excerpt=payload.content,
                    recorded_at=recorded_at,
                )

        turn = GeneratorConversationTurn(
            id=turn_id,
            content=payload.content,
            slot_key=payload.slot_key,
            option_id=selected_option_id,
            used_default=payload.use_default,
            pasted_documents=pasted_documents,
            created_at=recorded_at,
        )
        turns = [*row.turns, turn.model_dump(mode="json")]
        if len(turns) > TURN_LIMIT:
            raise GeneratorConversationConflictError(
                "Conversation turn limit reached: 200 turns. Summarize this conversation or start a new one."
            )

        slots = dict(row.slots)
        if payload.slot_key is not None and slot_value is not None and slot_provenance is not None:
            slots[payload.slot_key] = GeneratorSlotState(
                value=slot_value,
                status="confirmed",
                provenance=slot_provenance,
            ).model_dump(mode="json")

        row.turns = turns
        row.slots = slots
        row.updated_at = recorded_at
        ledger = db.scalar(
            select(GeneratorIdempotencyLedgerModel).where(
                GeneratorIdempotencyLedgerModel.tenant_id == tenant_id,
                GeneratorIdempotencyLedgerModel.operation == CONVERSATION_TURN_OPERATION,
                GeneratorIdempotencyLedgerModel.key == normalized_key,
            )
        )
        if ledger is None:
            raise RuntimeError("generator idempotency reservation disappeared")
        ledger.result_ref = str(turn_id)
        db.commit()
        db.refresh(row)
        return _conversation_from_row(row)


def summarize_conversation(
    *,
    user: UserContext,
    conversation_id: UUID,
) -> BusinessContextPack:
    tenant_id = user.tenant_id
    with get_session_for_current_tenant() as db:
        conversation = db.scalar(
            select(GeneratorConversationModel)
            .where(
                GeneratorConversationModel.id == str(conversation_id),
                GeneratorConversationModel.tenant_id == tenant_id,
            )
            .with_for_update()
        )
        if conversation is None:
            raise GeneratorConversationNotFoundError

        if conversation.business_context_pack_id is not None:
            existing = db.scalar(
                select(BusinessContextPackModel).where(
                    BusinessContextPackModel.id == conversation.business_context_pack_id,
                    BusinessContextPackModel.tenant_id == tenant_id,
                )
            )
            if existing is not None:
                return BusinessContextPack.model_validate(
                    {
                        column.name: getattr(existing, column.name)
                        for column in BusinessContextPackModel.__table__.columns
                    }
                )

        slots = {
            slot_key: GeneratorSlotState.model_validate(conversation.slots.get(slot_key, {}))
            for slot_key in REQUIRED_SLOT_KEYS
        }
        missing = [
            SLOT_DISPLAY_NAMES[slot_key] for slot_key in REQUIRED_SLOT_KEYS if slots[slot_key].status != "confirmed"
        ]
        if missing:
            display = " and ".join(missing)
            raise GeneratorConversationConflictError(
                f"Cannot summarize: {display} not answered. Answer {display}, then summarize."
            )

        role_focus = slots["role_focus"]
        core_task = slots["core_task_description"]
        assert role_focus.value is not None
        assert core_task.value is not None
        assert role_focus.provenance is not None
        assert core_task.provenance is not None

        job_description = core_task.value
        job_description_provenance = DerivedFromSlotFieldProvenance(
            source="derived_from_slot",
            conversation_id=conversation_id,
            turn_id=core_task.provenance.turn_id,
            source_path="core_task_description",
            excerpt=job_description,
            recorded_at=core_task.provenance.recorded_at,
        )

        field_provenance = {
            "role_focus": role_focus.provenance,
            "core_task_description": core_task.provenance,
            "job_description": job_description_provenance,
        }
        pack = BusinessContextPack(
            tenant_id=tenant_id,
            name=role_focus.value,
            role_focus=role_focus.value,
            role_context={},
            job_description=job_description,
            core_task_description=core_task.value,
            materials_hints=[],
            examples=[],
            constraints={},
            field_provenance=field_provenance,
        )
        validate_pack_field_provenance(pack)
        pack_payload = pack.model_dump(mode="json")
        db.add(
            BusinessContextPackModel(
                id=str(pack.id),
                tenant_id=tenant_id,
                name=pack.name,
                role_focus=pack.role_focus,
                role_context=pack.role_context,
                job_description=pack.job_description,
                core_task_description=pack.core_task_description,
                materials_hints=[],
                examples=[],
                constraints={},
                field_provenance=pack_payload["field_provenance"],
                status=pack.status,
                created_at=pack.created_at,
                updated_at=pack.updated_at,
            )
        )
        conversation.business_context_pack_id = str(pack.id)
        conversation.status = "summarized"
        conversation.updated_at = _now()
        audit(user, "create", "business_context_pack", str(pack.id))
        db.commit()
        return pack

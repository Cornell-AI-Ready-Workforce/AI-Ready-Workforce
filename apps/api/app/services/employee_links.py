"""Operator employee CSV intake and stable assessment invitations."""

import csv
from datetime import datetime, timezone
from io import StringIO
import re

from fastapi import HTTPException

from app.core.principal_context import PrincipalContext, with_principal
from app.models.assessments import AssessmentRunModel
from app.models.organizations import OrganizationModel
from app.repositories.session_reads import session_gates
from app.schemas.org_portal import EmployeeLinkContext
from app.services.org_portal import (
    active_config, public_organization, org_portal_url, require_active_organization, shared_portal_session,
)

MAX_CSV_BYTES = 1024 * 1024
MAX_CSV_ROWS = 10000
_EMAIL = re.compile(r'[^\s@\x00-\x1f\x7f]+@[^\s@\x00-\x1f\x7f]+\.[^\s@\x00-\x1f\x7f]+')


def validate_employee_invitation(payload, org_slug):
    """Finish read-only root-invitation validation before launch opens a transaction."""
    tenant_id = payload["organization_id"]
    if not (payload.get("launch_metadata") or {}).get("employee_link") or not org_slug:
        raise HTTPException(404, "assessment link not found")
    principal = PrincipalContext(
        tenant_id=tenant_id, user_id=payload["launch_metadata"]["candidate_id"], actor_type="candidate_launch",
        roles=("candidate",),
    )
    with with_principal(principal), shared_portal_session(tenant_id) as db:
        org = db.get(OrganizationModel, tenant_id)
        run = db.get(AssessmentRunModel, payload.get("run_id"))
        expires = datetime.fromisoformat(payload["launch_expires_at"]) if payload.get("launch_expires_at") else None
        session = session_gates(db, tenant_id, [payload["session_id"]]).get(payload["session_id"]) if payload.get("session_id") else None
        if (
            org is None or org.is_scenario_library or org.slug != org_slug or run is None or run.organization_id != tenant_id
            or run.status == "closed" or payload.get("revoked_at") or payload.get("is_preview")
            or expires is None or expires <= datetime.now(timezone.utc)
            or (session is not None and (session.status == "void" or session.is_preview))
        ):
            raise HTTPException(404, "assessment link not found")
        if session is None:
            require_active_organization(org, 409)
        active_config(db, tenant_id)
        return EmployeeLinkContext(organization=public_organization(org), expires_at=expires, org_portal_url=org_portal_url(org.slug, ""))


def inspect_employee_link(token, org_slug):
    from app.services.assessment_runs_access import _find_participant_by_token

    return validate_employee_invitation(_find_participant_by_token(token), org_slug)


def parse_employee_csv(content: bytes) -> list[str]:
    """Report invalid records by 1-based data row, excluding the optional header."""
    if len(content) > MAX_CSV_BYTES:
        raise HTTPException(413, {'error_code': 'employee_csv_too_large', 'detail': 'CSV exceeds 1 MiB.'})
    invalid_csv = {'error_code': 'employee_csv_invalid', 'detail': 'CSV must be UTF-8 with valid email rows.'}
    try:
        decoded = content.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise HTTPException(422, invalid_csv) from None
    reader = csv.reader(StringIO(decoded, newline=''), strict=True)
    emails = []
    width = 1
    email_column = 0
    try:
        for row_number, row in enumerate(reader, 1):
            if row_number == 1:
                header = [value.strip().lower() for value in row]
                if 'email' in header:
                    if header.count('email') != 1:
                        raise HTTPException(422, {'error_code': 'employee_csv_invalid_header', 'detail': 'CSV requires one email column.'})
                    width, email_column = len(header), header.index('email')
                    continue
                if len(row) != 1 or '@' not in row[0]:
                    raise HTTPException(422, {'error_code': 'employee_csv_invalid_header', 'detail': 'CSV requires one email column.'})
            if len(emails) == MAX_CSV_ROWS:
                raise HTTPException(413, {'error_code': 'employee_csv_too_many_rows', 'detail': 'CSV exceeds 10,000 rows.'})
            if len(row) != width:
                raise HTTPException(422, {**invalid_csv, 'row': len(emails) + 1})
            email = row[email_column].strip().lower()
            if len(email) > 255 or not _EMAIL.fullmatch(email):
                raise HTTPException(422, {**invalid_csv, 'row': len(emails) + 1})
            emails.append(email)
    except csv.Error:
        raise HTTPException(422, {**invalid_csv, 'row': len(emails) + 1}) from None
    if not emails:
        raise HTTPException(422, {'error_code': 'employee_csv_no_rows', 'detail': 'CSV has no email rows.'})
    return emails


from hashlib import sha256
import json
import hmac
from uuid import UUID, uuid4
from sqlalchemy import select
from app.models.assessments import (ScenarioAssignmentModel, EmployeeUploadBatchModel, EmployeeLinkModel,
                                AssessmentParticipantModel)
from app.schemas.scenarios import EmployeeUploadBatch, EmployeeUploadListResponse
from app.services.org_portal import operator_target
from app.db.platform_operator_audit import append_operator_audit_in_session
from app.services.assessment_launch_tokens import derive_employee_launch_token, hash_assessment_launch_token
from app.repositories.store import store


def upload_employees(operator, tenant_id, *, scenario_id, file_name, content, idempotency_key):
    from app.services.assessment_launch_insert import require_launchable_family
    from app.services.assessment_runs_lifecycle import assessment_participant_payload
    from app.services.assessment_runs_records import _participant_model_from_payload
    from app.services.assessment_runs_protocol import _published_task_family
    from app.schemas.contracts import AssessmentRun

    emails = parse_employee_csv(content)
    file_name = file_name.replace('\\', '/').rsplit('/', 1)[-1]
    if not file_name or len(file_name) > 255 or any(ord(c) < 32 for c in file_name):
        raise HTTPException(422, {'error_code': 'employee_csv_invalid_file_name', 'detail': 'CSV file name is invalid.'})
    digest = sha256(json.dumps([str(scenario_id), file_name], separators=(',', ':')).encode() + b'\0' + content).hexdigest()
    with operator_target(operator, tenant_id), shared_portal_session(tenant_id, write=True) as db:
        org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == tenant_id).with_for_update())
        if org.is_scenario_library or not org.allowed_email_domain:
            raise HTTPException(409, {'error_code': 'employee_domain_unconfigured', 'detail': "Configure the organization's employee domain."})
        prior = db.scalar(select(EmployeeUploadBatchModel).where(EmployeeUploadBatchModel.tenant_id == tenant_id,
                                                                EmployeeUploadBatchModel.idempotency_key == idempotency_key))
        if prior:
            if prior.request_hash != digest:
                raise HTTPException(409, {'error_code': 'idempotency_key_reused', 'detail': 'Idempotency key was used with different content.'})
            return EmployeeUploadBatch.model_validate(prior)
        assignment = db.scalar(select(ScenarioAssignmentModel).where(ScenarioAssignmentModel.tenant_id == tenant_id,
            ScenarioAssignmentModel.scenario_id == str(scenario_id), ScenarioAssignmentModel.removed_at.is_(None)))
        if assignment is None:
            raise HTTPException(409, {'error_code': 'scenario_not_assigned', 'detail': 'Assign the scenario before uploading employees.'})
        run = db.scalar(select(AssessmentRunModel).where(AssessmentRunModel.organization_id == tenant_id,
            AssessmentRunModel.id == assignment.run_id).with_for_update())
        # A library push can rename the assignment until this transaction holds the run.
        db.refresh(assignment)
        if run.status == 'closed':
            raise HTTPException(409, {'error_code': 'assessment_run_closed', 'detail': 'Assessment run is closed.'})
        run_schema = AssessmentRun.model_validate(store.assessment_runs.get_in_session(db, UUID(run.id)))
        family = _published_task_family(UUID(run.task_family_id), tenant_id=tenant_id, db=db)
        # Before the batch row, so a CSV whose rows are all skipped commits no batch either.
        require_launchable_family(family)
        existing = set(db.scalars(select(EmployeeLinkModel.email).where(
            EmployeeLinkModel.tenant_id == tenant_id, EmployeeLinkModel.email.in_(set(emails)))))
        accepted = []
        duplicate_count = other_domain_count = 0
        for email in emails:
            if email.rsplit('@', 1)[1] != org.allowed_email_domain:
                other_domain_count += 1
            elif email in existing:
                duplicate_count += 1
            else:
                accepted.append(email)
                existing.add(email)
        batch = EmployeeUploadBatchModel(id=str(uuid4()), tenant_id=tenant_id, assignment_id=assignment.id,
            scenario_id=str(scenario_id), scenario_name=assignment.scenario_name, run_id=assignment.run_id,
            file_name=file_name, uploaded_by=operator.subject, links_issued=len(accepted),
            skipped_duplicate_count=duplicate_count, skipped_other_domain_count=other_domain_count,
            idempotency_key=idempotency_key, request_hash=digest)
        db.add(batch)
        db.flush()
        participants, links = [], []
        for index, email in enumerate(accepted):
            participant_id = uuid4()
            token = derive_employee_launch_token(tenant_id=tenant_id, batch_id=batch.id, participant_id=str(participant_id))
            payload = assessment_participant_payload(run=run_schema, task_family=family, tenant_id=tenant_id,
                participant_label='', participant_email=email, launch_token=token, participant_id=participant_id)
            payload['launch_metadata']['employee_link'] = True
            participants.append(_participant_model_from_payload(payload))
            links.append(EmployeeLinkModel(participant_id=str(participant_id), tenant_id=tenant_id, batch_id=batch.id,
                                           email=email, row_number=index))
        db.add_all(participants)
        db.flush()
        db.add_all(links)
        db.flush()
        store.audit_logs.append_in_session(db, {'tenant_id': tenant_id, 'actor_role': 'operator',
            'action': 'employee_upload', 'resource_type': 'employee_upload_batch', 'resource_id': batch.id,
            'metadata': {'scenario_id': batch.scenario_id, 'links_issued': batch.links_issued, 'skipped_duplicate_count': batch.skipped_duplicate_count,
                         'skipped_other_domain_count': batch.skipped_other_domain_count}})
        append_operator_audit_in_session(db, actor_subject=operator.subject, action='employee_upload', outcome='success', target_tenant_id=tenant_id)
        return EmployeeUploadBatch.model_validate(batch)


def list_uploads(db, tenant_id):
    return EmployeeUploadListResponse(items=[EmployeeUploadBatch.model_validate(row) for row in db.scalars(
        select(EmployeeUploadBatchModel).where(EmployeeUploadBatchModel.tenant_id == tenant_id).order_by(
            EmployeeUploadBatchModel.created_at.desc(), EmployeeUploadBatchModel.id))])


def download_links(db, tenant_id, batch_id):
    batch = db.scalar(select(EmployeeUploadBatchModel).where(EmployeeUploadBatchModel.tenant_id == tenant_id,
                                                            EmployeeUploadBatchModel.id == str(batch_id)))
    if batch is None:
        raise HTTPException(404, 'Employee upload not found')
    org = db.get(OrganizationModel, tenant_id)
    out = StringIO(newline='')
    writer = csv.writer(out)
    writer.writerow(['email', 'link'])
    for row, token_hash in db.execute(select(EmployeeLinkModel, AssessmentParticipantModel.launch_token_hash)
        .join(AssessmentParticipantModel, (AssessmentParticipantModel.organization_id == EmployeeLinkModel.tenant_id) &
            (AssessmentParticipantModel.id == EmployeeLinkModel.participant_id))
        .where(EmployeeLinkModel.tenant_id == tenant_id, EmployeeLinkModel.batch_id == batch.id)
        .order_by(EmployeeLinkModel.row_number)):
        token = derive_employee_launch_token(tenant_id=tenant_id, batch_id=batch.id, participant_id=row.participant_id)
        if not hmac.compare_digest(token_hash, hash_assessment_launch_token(token)):
            raise HTTPException(409, 'Stored employee link no longer matches the signing key or participant. Restore the original signing key; links cannot be rotated by download.')
        writer.writerow([row.email, org_portal_url(org.slug, f'/l/{token}')])
    return out.getvalue()

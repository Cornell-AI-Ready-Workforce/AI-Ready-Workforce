"""Inputs shared by the score replay worker and its disposable-stack driver."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random
from uuid import NAMESPACE_URL, uuid5

from scripts.scale_workload import model_delay

# Assumptions retained from the previous load gate, not measured scoring percentiles.
DEFAULT_DISTRIBUTION = {"median": 26, "p95": 109, "cap": 175}
SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parents[2]


def add_delay_options(parser):
    for kind in ("worker", "judge", "card"):
        for name, default in DEFAULT_DISTRIBUTION.items():
            parser.add_argument(f"--{kind}-delay-{name}-seconds", type=float, default=default)


def delay_distributions(args):
    distributions = {
        kind: {name: getattr(args, f"{kind}_delay_{name}_seconds") for name in DEFAULT_DISTRIBUTION}
        for kind in ("worker", "judge", "card")
    }
    for distribution in distributions.values():
        model_delay(random.Random(0), **distribution)
    return distributions


def prepare_arrivals(path: Path, *, seed: int):
    """Fresh databases create fresh session ids. Keep each synthetic arrival's replay identity stable."""
    rows = json.loads(path.read_text())
    for index, row in enumerate(rows):
        prefix = f"aiw-scale:{seed}:{row['tenant_id']}:{index}"
        row["study_entry"].update({name: str(uuid5(NAMESPACE_URL, f"{prefix}:{name}"))
                                   for name in ("participant_id", "assignment_id")})
    path.write_text(json.dumps(rows, indent=2) + "\n")
    return [f"{row['tenant_id']}:{row['study_entry']['participant_id']}:task-1" for row in rows]


def workload_contract(args):
    """Hash authored inputs, not their machine-specific paths or generated run identifiers."""
    root = args.family_manifest.resolve().parent
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()
                       and not any(part.startswith(".") for part in p.relative_to(root).parts)):
        digest.update(json.dumps([path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()]).encode())
    sources = {"driver_sha256": SCRIPTS / "workspace_load.py", "scale_workload_sha256": SCRIPTS / "scale_workload.py",
               "scale_artifacts_sha256": SCRIPTS / "scale_artifacts.py",
               "scale_latency_sha256": SCRIPTS / "scale_latency.py",
               "scale_post_submit_sha256": SCRIPTS / "scale_post_submit.py", "compose_sha256": ROOT / "deploy/scale/compose.yml"}
    return {name: getattr(args, name) for name in (
        "sessions", "tenants", "random_seed", "participants", "active_seconds", "api_containers", "worker_containers",
    )} | {"manifest_tree_sha256": digest.hexdigest(), "manifest_name": args.family_manifest.name,
         **{name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in sources.items()}}


def resolve_target(job):
    """Read only the synthetic arrival identity of this tenant's score target, before any timed model call."""
    from sqlalchemy import select
    from app.db.router import get_session_for_current_tenant
    from app.models.assessments import AssessmentParticipantModel

    with get_session_for_current_tenant() as db:
        row = db.execute(select(AssessmentParticipantModel.launch_metadata, AssessmentParticipantModel.attempt_index)
                         .where(AssessmentParticipantModel.organization_id == job.tenant_id,
                                AssessmentParticipantModel.session_id == job.target_id)).one()
    participant = row.launch_metadata.get("external_ref", {}).get("participant_id")
    if not participant:
        raise RuntimeError("scale_replay_target_missing")
    return f"{job.tenant_id}:{participant}:task-{row.attempt_index or 1}"

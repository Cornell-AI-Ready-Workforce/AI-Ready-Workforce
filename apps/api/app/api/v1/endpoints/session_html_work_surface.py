"""Build the session detail surface from an approved frozen HTML artifact."""
import hashlib

from fastapi import HTTPException, status

from app.schemas.simulation import HtmlWorkSurface


def html_work_surface_from_case(case) -> dict | None:
    for artifact in case.artifacts:
        artifact_type = str(artifact.get("type", "")).strip().lower()
        if artifact_type != "html":
            continue
        approval_status = str(artifact.get("approval_status") or artifact.get("status") or "").strip().lower()
        if artifact.get("approved") is not True and approval_status != "approved":
            continue
        html = artifact.get("html") if isinstance(artifact.get("html"), str) else artifact.get("content")
        if not isinstance(html, str) or not html.strip():
            continue

        computed_sha256 = hashlib.sha256(html.encode("utf-8")).hexdigest()
        approved_sha256 = artifact.get("approved_sha256")
        if isinstance(approved_sha256, str) and approved_sha256.strip():
            if approved_sha256.strip().lower() != computed_sha256:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "html_artifact_integrity_failed: "
                        "stored sha256 does not match approved html artifact content"
                    ),
                )
            integrity_verified = True
        else:
            integrity_verified = False

        name = str(artifact.get("name", "HTML work surface")).strip() or "HTML work surface"
        title = str(artifact.get("title", name)).strip() or name
        description = str(artifact.get("description", "")).strip() or None
        source_id = str(artifact.get("source_id", name)).strip() or name

        allowed_origins_raw = artifact.get("allowed_origins")
        allowed_origins = (
            [str(item) for item in allowed_origins_raw]
            if isinstance(allowed_origins_raw, list)
            else []
        )

        sandbox_flags_raw = artifact.get("sandbox_flags")
        sandbox_flags = (
            [str(item) for item in sandbox_flags_raw]
            if isinstance(sandbox_flags_raw, list) and sandbox_flags_raw
            else ["allow-scripts"]
        )

        csp_profile = (
            str(artifact.get("csp_profile")).strip()
            if isinstance(artifact.get("csp_profile"), str) and artifact.get("csp_profile").strip()
            else "assessment_sample_locked_v1"
        )

        approved_for_external = bool(artifact.get("approved_for_external_dry_run", False)) and integrity_verified

        min_height_value = artifact.get("min_height") if isinstance(artifact.get("min_height"), int) else None

        surface = HtmlWorkSurface(
            title=title,
            description=description,
            html=html,
            source_id=source_id,
            min_height=min_height_value,
            sha256=computed_sha256,
            allowed_origins=allowed_origins,
            sandbox_flags=sandbox_flags,
            csp_profile=csp_profile,
            postmessage_schema_version="2.0",
            approved_for_external_dry_run=approved_for_external,
        )
        return surface.model_dump(mode="json", by_alias=True, exclude_none=True)
    return None

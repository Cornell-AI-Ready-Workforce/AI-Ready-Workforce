from __future__ import annotations

import re

from fastapi import HTTPException, status

from app.repositories.store import store


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    if not slug:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid organization slug")
    return slug


def slug_for_organization_id(organization_id: str) -> str:
    existing = store.organizations.get(organization_id)
    if existing is not None:
        return str(existing["slug"])
    return _slugify(organization_id.replace("_", "-"))

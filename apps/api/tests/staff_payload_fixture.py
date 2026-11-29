"""Normalize generated identifiers and times without changing payload order."""
from datetime import datetime
import re
from uuid import UUID

_UUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
_ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?")


def normalize_payload(payload, rows, run, template, now):
    identifiers = {
        str(run.id): "RUN",
        str(template.id): "TEMPLATE-SESSION",
        str(template.task_family_id): "FAMILY",
        str(template.instrument_snapshot["case"]["id"]): "CASE",
    }
    for index, row in enumerate(sorted(rows, key=lambda item: item["created_at"])):
        identifiers[str(row["session_id"])] = f"SESSION-{index}"
        identifiers[str(row["id"])] = f"PARTICIPANT-{index}"
    generated = {}

    def identifier(match):
        value = match.group()
        if value not in identifiers:
            generated.setdefault(value, f"UUID-{len(generated)}")
        return identifiers.get(value, generated.get(value))

    def timestamp(match):
        value = datetime.fromisoformat(match.group())
        if value.tzinfo is None:
            value = value.replace(tzinfo=now.tzinfo)
        return f"TIME{(value - now).total_seconds():+.6f}s"

    def normalize(value):
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json", by_alias=True)
        if isinstance(value, datetime):
            value = value.isoformat()
        if isinstance(value, UUID):
            value = str(value)
        if isinstance(value, dict):
            return {
                normalize(key): (
                    "HASH"
                    if key in {"entry_hash", "prev_hash"}
                    and isinstance(item, str)
                    and re.fullmatch(r"[0-9a-f]{64}", item)
                    else normalize(item)
                )
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [normalize(item) for item in value]
        if isinstance(value, str):
            value = _UUID.sub(identifier, value)
            return _ISO_TIME.sub(timestamp, value)
        return value

    return normalize(payload)

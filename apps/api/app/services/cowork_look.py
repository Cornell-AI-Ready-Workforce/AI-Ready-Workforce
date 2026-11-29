"""Look fields and errors for the frozen Cowork brief."""

from typing import Any

from app.content.cowork_look import snapshot_look


class CoworkBriefError(ValueError):
    pass


def snapshot_brief_look(instrument_snapshot: dict[str, Any]) -> dict[str, Any]:
    try:
        look = snapshot_look(instrument_snapshot.get("flow_config", {}))
    except ValueError as exc:
        raise CoworkBriefError(str(exc)) from exc
    return {"look": look} if look is not None else {}

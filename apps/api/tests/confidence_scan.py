"""Find model confidence in a served payload (AGENTS.md: never on candidate or employer surfaces)."""

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel
from test_research_export_score_versions import _hidden


def confidence_leaks(value, path=""):
    """The path of each key and string value that names confidence or certainty, at any depth."""
    if isinstance(value, dict):
        return [found for key, item in value.items()
                for found in ([f"{path}.{key}"] if _hidden(key) else []) + confidence_leaks(item, f"{path}.{key}")]
    if isinstance(value, list):
        return [found for index, item in enumerate(value) for found in confidence_leaks(item, f"{path}[{index}]")]
    return [f"{path}={value!r}"] if isinstance(value, str) and _hidden(value) else []


def stored_confidences(*session_ids):
    """The confidence column of each stored score row of the sessions: the value the serving path must drop."""
    with SessionLocal() as db:
        return db.scalars(select(ScoreResultModel.confidence).where(
            ScoreResultModel.session_id.in_([str(session_id) for session_id in session_ids]))).all()

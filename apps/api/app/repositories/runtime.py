from __future__ import annotations

from app.repositories.sqlalchemy_repositories import (
    SQLAlchemyBusinessContextRepository,
    SQLAlchemyCaseRepository,
    SQLAlchemyGovernanceRepository,
    SQLAlchemyScoringRepository,
    SQLAlchemySessionRepository,
    SQLAlchemySourcePackRepository,
)
from app.repositories.store import store

business_context_repository = SQLAlchemyBusinessContextRepository(store)
source_pack_repository = SQLAlchemySourcePackRepository(store)
case_repository = SQLAlchemyCaseRepository(store)
session_repository = SQLAlchemySessionRepository(store)
scoring_repository = SQLAlchemyScoringRepository(store)
governance_repository = SQLAlchemyGovernanceRepository(store)

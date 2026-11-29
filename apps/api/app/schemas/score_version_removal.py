from pydantic import Field

from app.schemas.score_switch import ScoreSwitchResponse, ScoreSwitchReverse


class ScoreVersionRemovalRequest(ScoreSwitchReverse):
    payload_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class ScoreVersionRemovalResponse(ScoreSwitchResponse):
    payload: str
    payload_sha256: str

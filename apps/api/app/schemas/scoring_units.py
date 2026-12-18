"""The scoring unit: the files that make one library scenario scoreable (L537)."""
from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, field_validator, model_serializer

from app.schemas.score_protocols import StepsDimension


class ScoringUnit(BaseModel):
    """The scoring section of a scenario bundle: the files that make one scenario scoreable. rubric, binding, tiers and wording name files: a key of files, or, for rubric only, the engine draft 13 rubric by its package pin path. files maps each unit file path to its text. dimensions names the steps dimensions the unit scores (L760); a unit without it scores all four."""
    # Shape only; the unit checks at push, import and activation judge the content.
    model_config = ConfigDict(extra='forbid')
    version_label: str
    rubric: str
    binding: str
    tiers: str | None = None
    wording: str | None = None
    dimensions: list[StepsDimension] | None = Field(default=None, min_length=1)
    files: dict[str, str]

    @field_validator('dimensions')
    @classmethod
    def _unique(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and len(value) != len(set(value)):
            raise ValueError('each dimension may appear once')
        return value

    # No return annotation: pydantic then keeps the model schema in OpenAPI.
    @model_serializer(mode='wrap')
    def _omit_absent(self, handler: SerializerFunctionWrapHandler):
        # The canonical form leaves out an absent optional key, so the aiw_ops folder digest matches and a unit
        # without dimensions keeps its unit_sha256.
        data = handler(self)
        for key in ('tiers', 'wording', 'dimensions'):
            if data.get(key) is None:
                data.pop(key, None)
        return data

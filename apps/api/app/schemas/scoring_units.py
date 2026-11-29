"""The scoring unit: the files that make one library scenario scoreable (L537)."""
from pydantic import BaseModel, ConfigDict, SerializerFunctionWrapHandler, model_serializer


class ScoringUnit(BaseModel):
    """The scoring section of a scenario bundle: the files that make one scenario scoreable. rubric, binding, tiers and wording name files: a key of files, or, for rubric only, the engine draft 13 rubric by its package pin path. files maps each unit file path to its text."""
    # Shape only; the unit checks at push, import and activation judge the content.
    model_config = ConfigDict(extra='forbid')
    version_label: str
    rubric: str
    binding: str
    tiers: str | None = None
    wording: str | None = None
    files: dict[str, str]

    # No return annotation: pydantic then keeps the model schema in OpenAPI.
    @model_serializer(mode='wrap')
    def _omit_absent(self, handler: SerializerFunctionWrapHandler):
        # The canonical form leaves out an absent optional file, so the aiw_ops folder digest matches.
        data = handler(self)
        for key in ('tiers', 'wording'):
            if data.get(key) is None:
                data.pop(key, None)
        return data

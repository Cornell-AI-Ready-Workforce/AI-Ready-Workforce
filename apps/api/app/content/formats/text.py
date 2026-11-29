"""`text`: md, txt and other text files. Candidates edit the whole body."""

from app.content.formats.plain import plain_spec
from app.content.formats.spec import TEXT_SAVE

SPEC = plain_spec("text", TEXT_SAVE)

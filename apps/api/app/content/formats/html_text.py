"""`html_text`: an html file without a content mode, edited as text."""

from app.content.formats.plain import plain_spec
from app.content.formats.spec import TEXT_SAVE

SPEC = plain_spec("html_text", TEXT_SAVE)

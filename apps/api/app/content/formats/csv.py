"""`csv`: comma-separated data. Candidates edit the whole body as text (H4)."""

from dataclasses import replace

from app.content.formats.plain import plain_spec
from app.content.formats.profiles import spreadsheet_profile
from app.content.formats.spec import TEXT_SAVE

SPEC = replace(plain_spec("csv", TEXT_SAVE), profile=spreadsheet_profile)

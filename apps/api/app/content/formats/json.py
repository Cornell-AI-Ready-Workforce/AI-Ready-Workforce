"""`json`: JSON data. Candidates edit the whole body as text (H4)."""

from dataclasses import replace

from app.content.formats.plain import data_document_text, data_evidence_text, plain_spec
from app.content.formats.spec import TEXT_SAVE

SPEC = replace(plain_spec("json", TEXT_SAVE), feedback_evidence_text=data_evidence_text,
               document_text=data_document_text)

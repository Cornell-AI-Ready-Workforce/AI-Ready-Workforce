"""`workbook`: xlsx and xls data. Candidates do not edit it (H4)."""

from dataclasses import replace

from app.content.formats.plain import data_document_text, data_evidence_text, plain_spec
from app.content.formats.profiles import spreadsheet_profile

SPEC = replace(plain_spec("workbook"), feedback_evidence_text=data_evidence_text,
               document_text=data_document_text, profile=spreadsheet_profile)

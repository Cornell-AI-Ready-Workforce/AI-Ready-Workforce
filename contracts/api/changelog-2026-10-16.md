# API Changelog: 2026-10-16

Later changes: see [changelog.md](changelog.md).

- Research exports keep only `document_id` in each catering ledger citation of a moves `session_record` (`catering.ledger.services[].citations[]` and `catering.ledger.stated_totals[].citations[]`); the `quote` is removed (L305).
  From scorer 1.9.2 a ledger quote is a whole document line.
  The record columns and research export schema `1.2` are unchanged.

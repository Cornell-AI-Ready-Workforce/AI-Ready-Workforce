# API Change Policy (Pre-Release)

## Current Mode
This policy applies to the pre-release HTTP API. Preserve the
[production pilot contracts](../../AGENTS.md#build-invariants).

## Rules
1. Breaking changes are allowed if they improve architecture, speed, or correctness.
2. Every contract change must be documented in `contracts/api/changelog.md`.
3. Frontend teams must consume the latest contract snapshot and fixtures.
4. Deprecated fields should be removed quickly instead of preserved long-term.

## Coordination
- Update `contracts/api/openapi.yaml` and `apps/api/fixtures/api_examples.json` in the same change.
- Announce changed/removed endpoints and payload fields in the changelog entry.

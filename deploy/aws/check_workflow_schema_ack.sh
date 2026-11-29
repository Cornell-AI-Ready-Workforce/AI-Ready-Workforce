#!/usr/bin/env bash
set -euo pipefail
deployed_commit="$DEPLOYED_API_SHA"
if ! git merge-base --is-ancestor "$deployed_commit" "$RELEASE_SHA"; then
  echo "deployed API commit is not an ancestor of the requested release; select a release descended from the deployed commit" >&2
  exit 1
fi
if ! git diff --quiet "$deployed_commit" "$RELEASE_SHA" -- \
  apps/api/alembic \
  apps/api/app/models; then
  if [[ -z "$SCHEMA_ACK" ]]; then
    echo "database schema files changed; this workflow never runs migrations" >&2
    echo "apply the matching one-shot from deploy/aws/one-shots/ to the staging database first" >&2
    echo "then dispatch again with workflow_dispatch from main, revision=$REQUESTED_TAG, confirmation=deploy-staging, and schema_ack set to that one-shot filename" >&2
    git diff --name-only "$deployed_commit" "$RELEASE_SHA" -- \
      apps/api/alembic \
      apps/api/app/models >&2
    exit 1
  fi
  if [[ "$SCHEMA_ACK" == */* || ! -f "deploy/aws/one-shots/$SCHEMA_ACK" ]]; then
    echo "schema_ack must be the bare filename of an existing file. Check deploy/aws/one-shots/$SCHEMA_ACK and dispatch again with the applied one-shot filename." >&2
    echo "A one-shot kept outside the public tree cannot be acknowledged from a hosted checkout." >&2
    exit 1
  fi
  echo "schema change acknowledged: deploy/aws/one-shots/$SCHEMA_ACK applied out-of-band; changed schema files:" >&2
  git diff --name-only "$deployed_commit" "$RELEASE_SHA" -- \
    apps/api/alembic \
    apps/api/app/models >&2
elif [[ -n "$SCHEMA_ACK" ]]; then
  echo "schema_ack was provided but no schema files changed; dispatch again with schema_ack empty" >&2
  exit 1
fi

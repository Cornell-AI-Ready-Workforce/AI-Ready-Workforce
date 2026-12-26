#!/usr/bin/env bash
# Start POSTGRES_COUNT healthy containers of the pinned image on consecutive ports from 5432.
set -euo pipefail

image=public.ecr.aws/docker/library/postgres:18.6-trixie@sha256:06cad38a5d9f5d24b4d83d86def30795d5e4b757fedbf5281172b576dedcd941
# The start-postgres action writes the cache once per version of this file, and GitHub scopes it to
# the branch and to main, so a hit restores a tarball that a previous run
# of this repo saved from the pinned digest. A loaded image has no repo
# digest, so both paths run the local aiw-postgres:ci tag.
tarball=~/.cache/aiw/postgres-image.tar
if [ -f "$tarball" ]; then
  docker load --input "$tarball"
  echo 'Postgres image: cache hit'
else
  for attempt in 1 2 3; do
    if docker pull "$image"; then break; fi
    if [ "$attempt" = 3 ]; then
      echo 'Postgres image pull failed after 3 attempts' >&2
      exit 1
    fi
    sleep "$((attempt * 5 + RANDOM % 5))"
  done
  docker tag "$image" aiw-postgres:ci
  mkdir -p "$(dirname "$tarball")"
  docker save aiw-postgres:ci --output "$tarball"
  echo 'Postgres image: pulled'
fi
for index in $(seq "$POSTGRES_COUNT"); do
  docker run --pull=never --detach --name "aiw-postgres-$index" \
    --env POSTGRES_USER=aiw --env POSTGRES_PASSWORD=aiw --env "POSTGRES_DB=$POSTGRES_DB" \
    --publish "$((5431 + index)):5432" \
    aiw-postgres:ci
done
# The entrypoint's temporary server only listens on a Unix socket.
for index in $(seq "$POSTGRES_COUNT"); do
  for attempt in {1..90}; do
    if docker exec "aiw-postgres-$index" pg_isready -h 127.0.0.1 -p 5432 -U aiw -d "$POSTGRES_DB" -t 1; then
      continue 2
    fi
    sleep 1
  done
  docker logs "aiw-postgres-$index"
  echo 'Postgres failed TCP readiness after 90 attempts' >&2
  exit 1
done

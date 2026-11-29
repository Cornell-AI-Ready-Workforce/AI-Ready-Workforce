#!/usr/bin/env bash
set -euo pipefail

container="$1"
port="$2"
if docker ps --format "{{.Names}}" | grep -qx "$container"; then
  exit 0
fi
if docker ps -a --format "{{.Names}}" | grep -qx "$container"; then
  docker start "$container"
else
  docker run --name "$container" -e POSTGRES_USER=aiw -e POSTGRES_PASSWORD=aiw -e POSTGRES_DB=aiw \
    -p "127.0.0.1:$port:5432" \
    -d postgres:18.6-trixie@sha256:06cad38a5d9f5d24b4d83d86def30795d5e4b757fedbf5281172b576dedcd941
fi

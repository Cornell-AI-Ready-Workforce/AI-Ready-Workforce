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
    -d postgres:18.7-trixie@sha256:5bf055c7e002b432aea71501b03b09c53097f68e4456a87529efb48637fae579
fi

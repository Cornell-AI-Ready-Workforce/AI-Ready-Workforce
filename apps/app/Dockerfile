ARG NODE_IMAGE=public.ecr.aws/docker/library/node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33

FROM ${NODE_IMAGE} AS base

RUN npm install --global npm@12.2.3

WORKDIR /app

FROM base AS deps

COPY apps/app/package.json apps/app/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci

FROM base AS builder

ENV NEXT_TELEMETRY_DISABLED=1

COPY --from=deps /app/node_modules ./node_modules
COPY apps/app ./

ARG NEXT_PUBLIC_AIW_TELEMETRY_ENABLED=true
ENV NEXT_PUBLIC_AIW_TELEMETRY_ENABLED=${NEXT_PUBLIC_AIW_TELEMETRY_ENABLED}

RUN --mount=type=cache,target=/app/.next/cache npm run build

FROM ${NODE_IMAGE} AS runtime-files

# Install only the server libraries, certificates and Alpine package records.
# Neither the build tools nor a shell belong in the running image.
RUN mkdir -p /runtime/tmp && chmod 1777 /runtime/tmp && \
    apk --root /runtime --initdb --no-cache --keys-dir /etc/apk/keys \
        --repositories-file /etc/apk/repositories add \
        alpine-release alpine-baselayout-data ca-certificates-bundle libstdc++ libgcc musl

FROM scratch AS runner

COPY --from=runtime-files /runtime/ /
COPY --from=runtime-files /usr/local/bin/node /nodejs/bin/node

ENV PATH=/nodejs/bin

ARG GIT_SHA
ARG BUILD_ID

LABEL org.opencontainers.image.revision="${GIT_SHA}" \
    org.opencontainers.image.version="${BUILD_ID}"

ENV HOSTNAME=0.0.0.0 \
    NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production \
    PORT=3000

WORKDIR /app

COPY --from=builder --chown=65532:65532 /app/.next/standalone ./
COPY --from=builder --chown=65532:65532 /app/.next/static ./.next/static
COPY --from=builder --chown=65532:65532 /app/public ./public

EXPOSE 3000

# Exceed the ALB idle timeout (300s) so the ALB never reuses a connection the
# server has already closed (intermittent ELB 502s otherwise).
ENV KEEP_ALIVE_TIMEOUT=310000

USER 65532:65532
ENTRYPOINT ["/nodejs/bin/node"]
CMD ["server.js"]

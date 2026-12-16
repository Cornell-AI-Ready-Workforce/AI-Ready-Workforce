ARG NODE_IMAGE=public.ecr.aws/docker/library/node:26.15.0-bookworm-slim@sha256:4a5807762790d6e489c993634938788d597859e636be4c5219f4f3690119ba2f

FROM ${NODE_IMAGE} AS base

RUN npm install --global npm@12.2.2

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

FROM gcr.io/distroless/nodejs26-debian13:nonroot@sha256:98f3e55809fbef854a14bbcfc7a83e70906ff818643b60ff1c997a1c9ff49ac9 AS runner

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

CMD ["server.js"]

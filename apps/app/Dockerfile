ARG NODE_IMAGE=public.ecr.aws/docker/library/node:26.15.1-bookworm-slim@sha256:91800df00693b328158b9ed5ed77eb28d63afdba500fed37789eed57dc17e214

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

FROM gcr.io/distroless/nodejs26-debian13:nonroot@sha256:1999add58ac3e8267655ac284abb7a518edd4bc39c2d41fa77beb50844421661 AS runner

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

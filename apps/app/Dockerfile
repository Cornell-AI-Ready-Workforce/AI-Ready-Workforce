ARG NODE_IMAGE=public.ecr.aws/docker/library/node:26.13.1-bookworm-slim@sha256:0042e17d232a87a2cd485be1da7900fca4d10a4ad11b29e9285da1d2e54798c9

FROM ${NODE_IMAGE} AS deps

RUN npm install --global npm@12.2.2

WORKDIR /app

COPY apps/app/package.json apps/app/package-lock.json ./
RUN npm ci

FROM ${NODE_IMAGE} AS builder

RUN npm install --global npm@12.2.2

ENV NEXT_TELEMETRY_DISABLED=1

WORKDIR /app

COPY --from=deps /app/node_modules ./node_modules
COPY apps/app ./

ARG NEXT_PUBLIC_AIW_TELEMETRY_ENABLED=true
ENV NEXT_PUBLIC_AIW_TELEMETRY_ENABLED=${NEXT_PUBLIC_AIW_TELEMETRY_ENABLED}

RUN --mount=type=cache,target=/app/.next/cache npm run build

FROM gcr.io/distroless/nodejs26-debian13:nonroot@sha256:a84242e747fbb5aaaa0180c273b6f7130ca34b3300082192ef58eea96089eb3c AS runner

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

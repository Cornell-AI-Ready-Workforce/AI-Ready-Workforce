ARG AL2023_IMAGE=public.ecr.aws/amazonlinux/amazonlinux@sha256:9e9af0f7601231ecd771b27e649d6a6e857f3b527d269950c648cc5eaf4cfa1f

FROM ${AL2023_IMAGE} AS builder

RUN dnf install -y python3.14 ca-certificates \
    && dnf clean all

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /bin/

WORKDIR /app

COPY pyproject.toml uv.lock ./

# --no-install-workspace also skips the packages/aiw-scoring member, copied below.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --python /usr/bin/python3.14 --frozen --no-dev --no-install-workspace

COPY packages/aiw-scoring ./packages/aiw-scoring
# The root project installs as an editable package whose .pth names
# /app/apps/api. Its build reads README.md and finds packages under
# apps/api, so the package marker stands in for the source copied below.
COPY README.md ./
COPY apps/api/app/__init__.py ./apps/api/app/

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --python /usr/bin/python3.14 --frozen --no-dev

FROM ${AL2023_IMAGE} AS runtime

RUN dnf install -y python3.14 bash ca-certificates tzdata shadow-utils \
    && dnf clean all \
    && groupadd --system --gid 1001 aiw \
    && useradd --system --uid 1001 --gid aiw --home-dir /app aiw \
    && mkdir -p /tmp \
    && chown aiw:aiw /tmp \
    && chmod 1777 /tmp

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=builder --chown=aiw:aiw /app/.venv ./.venv

# Source comes from the build context, least often changed first, so an
# apps/api change reuses the .venv layer. The venv's editable aiw-scoring
# install points at /app/packages/aiw-scoring/src.
COPY --chown=aiw:aiw packages/aiw-scoring ./packages/aiw-scoring
COPY --chown=aiw:aiw examples/assessments/mint-manifests/generator-smoke ./examples/assessments/mint-manifests/generator-smoke
COPY --chown=aiw:aiw deploy/aws/one-shots ./deploy/aws/one-shots
COPY --chown=aiw:aiw apps/api ./apps/api

VOLUME ["/tmp"]

USER aiw

EXPOSE 8000

# Last, because every build passes a new GIT_SHA and BUILD_ID.
ARG GIT_SHA
ARG BUILD_ID

LABEL org.opencontainers.image.revision="${GIT_SHA}" \
    org.opencontainers.image.version="${BUILD_ID}"

CMD ["sh", "-c", "python apps/api/scripts/validate_runtime_env.py && exec python -m uvicorn app.main:app --app-dir apps/api --host 0.0.0.0 --port 8000 --timeout-keep-alive 310"]

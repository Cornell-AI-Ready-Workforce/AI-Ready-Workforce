ARG AL2023_IMAGE=public.ecr.aws/amazonlinux/amazonlinux@sha256:5c6ed3b38335b2aa424a045f1e564c8c508409ead0ff3f8bf5e62c31b94082cb

FROM ${AL2023_IMAGE} AS builder

RUN dnf install -y python3.14 ca-certificates \
    && dnf clean all

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY --from=ghcr.io/astral-sh/uv:0.13.5@sha256:32a7bb39b496babbd997b0a39a4d66c126bdaf5661b302bf6f06abda8deca6ff /uv /uvx /bin/

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./

# --no-install-workspace also skips the packages/aiw-scoring member, copied below.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --python /usr/bin/python3.14 --frozen --no-dev --no-install-workspace

COPY apps/api ./apps/api
COPY packages/aiw-scoring ./packages/aiw-scoring
COPY examples/assessments/mint-manifests/generator-smoke ./examples/assessments/mint-manifests/generator-smoke
COPY deploy/aws/one-shots ./deploy/aws/one-shots

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --python /usr/bin/python3.14 --frozen --no-dev

FROM ${AL2023_IMAGE} AS runtime

RUN dnf install -y python3.14 bash ca-certificates tzdata shadow-utils \
    && dnf clean all \
    && groupadd --system --gid 1001 aiw \
    && useradd --system --uid 1001 --gid aiw --home-dir /app aiw

ARG GIT_SHA
ARG BUILD_ID

LABEL org.opencontainers.image.revision="${GIT_SHA}" \
    org.opencontainers.image.version="${BUILD_ID}"

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY --from=builder --chown=aiw:aiw /app /app

RUN mkdir -p /tmp \
    && chown aiw:aiw /tmp \
    && chmod 1777 /tmp

VOLUME ["/tmp"]

USER aiw

EXPOSE 8000

CMD ["sh", "-c", "python apps/api/scripts/validate_runtime_env.py && exec python -m uvicorn app.main:app --app-dir apps/api --host 0.0.0.0 --port 8000 --timeout-keep-alive 310"]

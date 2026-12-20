# The public site's API. Built from the repository root: docker compose -f deploy/compose.yaml build
# No secret is copied or baked in: the keys arrive as environment variables when the container starts.
FROM ghcr.io/astral-sh/uv:0.13.9 AS uv
FROM python:3.12-slim-bookworm

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# /srv/rag is the data volume: index bundles, the private archive, saved runs. /srv/public holds the files the web
# server hands out. Owned by the app's user so a new named volume starts writable.
RUN useradd --create-home --uid 1000 rag \
    && install -d -o rag -g rag /srv/rag /srv/rag/index /srv/rag/archive /srv/rag/runs /srv/public

# Torch is only for PDF table extraction, which runs on the Mac, so it is left out of this image.
COPY pyproject.toml uv.lock ./
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_LINK_MODE=copy uv sync --locked --no-dev --no-install-project --no-python-downloads \
        --no-install-package torch --no-install-package torchvision

COPY scripts/ scripts/
COPY api/ api/
# The feedback steps read the answer metrics' names and threshold from here; the rest of evals/ stays out.
COPY evals/__init__.py evals/
COPY evals/answer_quality/__init__.py evals/answer_quality/files.py evals/answer_quality/
COPY sources.json ./
USER rag
EXPOSE 8000
CMD ["python", "-m", "api", "--host", "0.0.0.0", "--port", "8000"]

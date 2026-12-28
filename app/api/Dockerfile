# syntax=docker/dockerfile:1
# Build with the repository root as the context, so the workspace lockfile is available:
#   docker build -f app/api/Dockerfile -t flock-api .

FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /bin/uv
# CI resets every file's timestamp, and Python ignores compiled files whose source's timestamp
# changed. So compiled files are matched by hash instead, unchecked since the sources never change.
ENV UV_COMPILE_BYTECODE=1 \
    PYC_INVALIDATION_MODE=UNCHECKED_HASH \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# Dependencies first, so source changes don't invalidate this layer: the locked versions (with
# hashes) of everything this project depends on.
WORKDIR /workspace
COPY pyproject.toml uv.lock ./
COPY app/api/pyproject.toml app/api/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --package flock-app-api --no-dev --no-default-groups \
        --no-emit-workspace -o /tmp/requirements.txt \
    && uv venv /opt/venv \
    && uv pip install --python /opt/venv/bin/python --require-hashes -r /tmp/requirements.txt

COPY app/api/app.py app/api/__init__.py /app/app/api/
COPY app/api/src /app/app/api/src
COPY app/api/scripts /app/app/api/scripts
# Hugging Face imports (D124) run flock.hub's own code, which reads Flock's credentials module.
COPY flock/hub /app/flock/hub
COPY flock/cli/__init__.py flock/cli/credentials.py /app/flock/cli/
# The item comparison (025, D185) and the items (027) run eval's own diff and items, whose
# reader needs no torch (D186).
COPY flock/eval/__init__.py flock/eval/dataset.py flock/eval/diff.py flock/eval/items.py \
    flock/eval/outcomes.py flock/eval/provenance.py flock/eval/results.py /app/flock/eval/
RUN /opt/venv/bin/python -m compileall -q --invalidation-mode unchecked-hash /app


FROM python:3.14-slim
RUN useradd --system --uid 10001 --home-dir /data flock \
    && mkdir -p /data \
    && chown -R flock /data
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app /app
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app
USER flock
WORKDIR /data
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=60s \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
# Stay above the 90 s Traefik keeps idle connections: if uvicorn closes one just as Traefik sends a
# POST on it, the client gets a 502.
CMD ["uvicorn", "app.api.app:app", "--host", "0.0.0.0", "--port", "8080", "--timeout-keep-alive", "100"]

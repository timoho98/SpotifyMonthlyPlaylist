# syntax=docker/dockerfile:1

# python:3.13-slim (Debian), pinned by digest. To update: look up the new digest
# of python:3.13-slim and change it in both stages.
ARG PYTHON_IMAGE=python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

FROM ${PYTHON_IMAGE} AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.12 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ ./src/
RUN uv sync --frozen --no-dev --no-editable

FROM ${PYTHON_IMAGE}
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY docker/entrypoint.sh /app/docker/entrypoint.sh
# setpriv (util-linux) drops root after fixing /config ownership; fail the build if missing.
RUN chmod 0755 /app/docker/entrypoint.sh && command -v setpriv
ENV PATH=/app/.venv/bin:$PATH \
    TZ=America/Los_Angeles \
    PYTHONUNBUFFERED=1
EXPOSE 8000
VOLUME /config
# urlopen raises on a 503, which also exits non-zero.
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
    CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"
ENTRYPOINT ["/app/docker/entrypoint.sh"]

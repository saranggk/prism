# One image for the API and the worker; compose picks the command.
FROM python:3.11-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.11.19 /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1

# The code lives in /app/server, so Prism's data directory resolves to /app/data.
WORKDIR /app/server
COPY pyproject.toml uv.lock ./
# The cache mount keeps uv's download cache out of the image but reuses it across builds.
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev

RUN useradd --create-home --uid 1000 prism \
    && mkdir -p /app/data \
    && chown prism:prism /app/data
USER prism

EXPOSE 8000
CMD ["uvicorn", "prism.main:app", "--host", "0.0.0.0", "--port", "8000"]

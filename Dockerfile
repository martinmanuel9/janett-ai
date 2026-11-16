# One image runs both services. Compose picks the command.
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /usr/local/bin/uv
# The opendis dependency is a git URL, so the build needs git.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim
RUN useradd --system --create-home --uid 10001 janett \
    && mkdir /data && chown janett /data
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 JANETT_DB=/data/janett.db
USER janett
WORKDIR /home/janett
EXPOSE 8000 8050
CMD ["uvicorn", "janett_ai.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

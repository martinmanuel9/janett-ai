# One image runs both services. Compose picks the command.

# Build the janett_ui components and the Tailwind CSS. The generator step
# runs dash-generate-components through uvx with the locked Dash version.
FROM node:22-slim AS frontend
COPY --from=ghcr.io/astral-sh/uv:0.11.8 /uv /uvx /usr/local/bin/
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./frontend/
RUN npm --prefix frontend ci
COPY uv.lock .python-version ./
COPY frontend ./frontend
# Tailwind also scans the Dash screens for class names.
COPY src ./src
RUN npm --prefix frontend run build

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
COPY --from=frontend /app/src/janett_ui ./src/janett_ui
COPY --from=frontend /app/src/janett_ai/ui/assets ./src/janett_ai/ui/assets
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim
RUN useradd --system --create-home --uid 10001 janett \
    && mkdir /data && chown janett /data
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 JANETT_SQLITE_PATH=/data/janett.db
USER janett
WORKDIR /home/janett
EXPOSE 8000 8050
CMD ["uvicorn", "janett_ai.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

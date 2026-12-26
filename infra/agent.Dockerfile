FROM ghcr.io/astral-sh/uv:0.13.13 AS uv
FROM python:3.12-slim

COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV PATH="/app/.venv/bin:${PATH}"

COPY pyproject.toml uv.lock ./
ARG UV_GROUP=
RUN uv sync --locked --no-dev --no-install-project ${UV_GROUP:+--group "$UV_GROUP"}

COPY src/ src/
COPY alembic.ini ./
RUN uv sync --locked --no-dev --no-editable ${UV_GROUP:+--group "$UV_GROUP"}

CMD ["uvicorn", "lms.agent.main:app", "--host", "0.0.0.0", "--port", "8000", "--root-path", "/agent"]

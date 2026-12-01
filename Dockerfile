FROM ghcr.io/astral-sh/uv:0.13.6 AS uv
FROM python:3.13-slim

WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/ig-venv PATH=/opt/ig-venv/bin:$PATH

COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY app ./app
RUN uv sync --locked --no-editable

RUN mkdir -p /app/output
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

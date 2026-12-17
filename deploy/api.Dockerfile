FROM python:3.12.16 AS base

WORKDIR app

COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /uvx /bin/

RUN apt update && \
    apt install -y gettext

COPY pyproject.toml uv.lock ./

FROM base AS development

RUN uv sync --locked

COPY manage.py .

COPY locale locale

COPY whimo whimo

FROM base AS production

RUN uv sync --locked --no-dev

COPY manage.py .

COPY locale locale

COPY whimo whimo

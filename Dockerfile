FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src ./src

RUN uv sync --frozen --no-dev

COPY .env.example /app/

ENV PYTHONUNBUFFERED=1 \
    PORT=8792 \
    DUMATE_AUTO_LAUNCH=false

EXPOSE 8792

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8792/health')" || exit 1

CMD ["uv", "run", "--frozen", "--no-dev", "dumate2api", "server"]

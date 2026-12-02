FROM python:3.13-slim

LABEL org.opencontainers.image.title="airports-etl" \
      org.opencontainers.image.description="ETL pipeline that summarizes Central American airports from OurAirports data" \
      org.opencontainers.image.source="https://github.com/JorgeDiez10/airports-etl"

COPY --from=ghcr.io/astral-sh/uv:0.12.18 /uv /bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache

COPY src/ ./src/
COPY tests/ ./tests/
COPY data/ ./data/

ENV PATH=/app/.venv/bin:${PATH} PYTHONPATH=/app/src

ENTRYPOINT ["python", "-m", "airports_etl.pipeline"]
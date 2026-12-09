FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src
WORKDIR /app

COPY src/ ./src/
COPY config/ ./config/
COPY web/ ./web/
COPY scripts/ ./scripts/

RUN mkdir -p /app/state
CMD ["python3", "-m", "sacebot", "poll"]

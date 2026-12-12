FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml ./
COPY app ./app

RUN pip install --no-cache-dir . && playwright install --with-deps chromium

COPY web ./web
COPY public_samples ./public_samples
COPY fixtures ./fixtures

ENV PORT=8080
ENV COPILOTO_DB_PATH=/tmp/copiloto.db
ENV PYTHONUNBUFFERED=1

EXPOSE 8080

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]

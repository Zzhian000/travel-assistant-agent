FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    APP_MODE=demo \
    INLINE_WORKER=true \
    FORWARDED_ALLOW_IPS=127.0.0.1

WORKDIR /app

COPY backend/requirements.lock /app/requirements.lock
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" -r /app/requirements.lock

COPY backend/app /app/app
COPY backend/openapi_v1.json /app/openapi_v1.json
COPY backend/scripts /app/scripts
COPY migrations /app/migrations

RUN useradd --create-home --uid 10001 travel \
    && mkdir -p /data \
    && chown -R travel:travel /data /app

USER travel
EXPOSE 8000

CMD ["sh", "-c", "python -m app.migrate && uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=${FORWARDED_ALLOW_IPS:-127.0.0.1}"]

FROM ghcr.io/astral-sh/uv:0.10.7@sha256:edd1fd89f3e5b005814cc8f777610445d7b7e3ed05361f9ddfae67bebfe8456a AS uv
FROM python:3.12.16-alpine3.25@sha256:3ed2b2d6f92e4b4fce1ae0ea0e6759f05799626387ec288962e947565ab7d3dc AS base
RUN apk upgrade --no-cache busybox busybox-binsh ssl_client krb5-libs sqlite-libs
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

FROM base AS builder
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache --no-python-downloads

FROM base AS runtime
# Only the builder installs dependencies. Keep pip out of the running service.
RUN /usr/local/bin/python -m pip uninstall -y pip && \
    addgroup -S -g 10001 cloudops && \
    adduser -S -D -H -u 10001 -G cloudops cloudops
COPY --from=builder /app/.venv /app/.venv
RUN mkdir /data && chown 10001:10001 /data
COPY warehouse/ ./warehouse/
COPY app/ ./app/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=15s --start-period=5s --retries=3 \
    CMD ["python", "-S", "-c", "from urllib.request import urlopen; r = urlopen('http://127.0.0.1:8000/health', timeout=2); import sys; sys.exit(0 if r.status == 200 else 1)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

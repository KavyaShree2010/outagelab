# One image for the whole lab. The SERVICE variable picks what the container runs:
#   SERVICE=shop | inventory | payments   -> that API service
#   SERVICE=remediator                    -> the auto-remediation bot
#   SERVICE=simulator                     -> the traffic simulator

# ---------- Stage 1: install dependencies ----------
FROM python:3.12-slim AS builder
WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# ---------- Stage 2: small runtime image ----------
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SERVICE=shop \
    PORT=8000

# Never run as root inside the container
RUN useradd --create-home --uid 1000 app
COPY --from=builder /install /usr/local
WORKDIR /app
# Where the remediator writes incident reports
RUN mkdir -p /app/incidents && chown app:app /app/incidents
COPY --chown=app:app services ./services
COPY --chown=app:app simulator ./simulator
COPY --chown=app:app chaos ./chaos

ARG VERSION=dev
ENV APP_VERSION=${VERSION}
USER app
EXPOSE 8000

# Docker asks every 10 s "are you healthy?" (the simulator has no API, so it always says yes)
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD sh -c '[ "$SERVICE" = simulator ] || python -c "import urllib.request; urllib.request.urlopen(\"http://localhost:8000/health\", timeout=2)"'

CMD ["sh", "-c", "if [ \"$SERVICE\" = simulator ]; then exec python simulator/simulate.py; else exec uvicorn services.$SERVICE.main:app --host 0.0.0.0 --port $PORT; fi"]

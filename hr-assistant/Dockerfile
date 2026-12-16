FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH="/opt/venv/bin:$PATH"
# Local OCR for scanned pages of policy documents.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
  && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml uv.lock ./
# AGENT_SDK=1 adds the Claude Agent SDK (Phase 7 trial, with its bundled CLI); 0 leaves it out.
ARG AGENT_SDK=0
RUN if [ "$AGENT_SDK" = "1" ]; then uv sync --frozen --no-dev --group agent-sdk --no-install-project; \
  else uv sync --frozen --no-dev --no-install-project; fi
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
RUN useradd --create-home --uid 10001 assistant \
  && mkdir -p /models /policy-files && chown assistant:assistant /models /policy-files
# Speech and search model files live in a named volume mounted at /models (compose): not in the image,
# and downloaded once, not on every start.
# Fewer allocator arenas: freed search and speech buffers go back to the system.
ENV MALLOC_ARENA_MAX=2 MALLOC_TRIM_THRESHOLD_=131072
ENV HF_HUB_DISABLE_TELEMETRY=1 WHISPER_DOWNLOAD_ROOT=/models
USER assistant
EXPOSE 8100
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/health', timeout=3)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100", "--proxy-headers"]

FROM python:3.12-slim-bookworm AS build
RUN pip install --no-cache-dir uv==0.11.32
WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --all-extras

# Speech models go into the image, checked against pinned hashes. The running
# container then needs no downloads. Add "vosk" here to use STT_PROVIDER=vosk.
ARG MODELS="silero-vad moonshine piper"
COPY app/__init__.py app/config.py app/
COPY app/speech/__init__.py app/speech/models.py app/speech/
RUN .venv/bin/python -m app.speech.models $MODELS


FROM python:3.12-slim-bookworm
RUN useradd --system --no-create-home confessor
WORKDIR /srv
COPY --from=build /srv/.venv .venv
COPY --from=build /srv/models models
COPY app app
ENV PATH=/srv/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER confessor
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --start-interval=2s CMD \
    ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

# Only the web container can reach this port, and Caddy sets the client address
# header itself, so the header can be trusted. Uvicorn logs visitor addresses at its
# default level, and this app has no business keeping a list of who came to talk.
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--ws-max-size", "65536", "--log-level", "warning"]

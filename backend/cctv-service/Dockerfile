# syntax=docker/dockerfile:1.7
FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.8.11 /uv /usr/local/bin/
ENV UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PYTHONUNBUFFERED=1 YOLO_CONFIG_DIR=/tmp/ultralytics \
    YOLO_WEIGHTS=/app/yolo26n.pt
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --user-group cctv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev
# Fail the build, not the first live segment, if weights cannot be acquired.
RUN uv run --frozen --no-dev python -c "from ultralytics import YOLO; YOLO('yolo26n.pt')" \
    && test -s "$YOLO_WEIGHTS" && chown -R cctv:cctv "$YOLO_CONFIG_DIR"
COPY main.py README.md ./
COPY src ./src
COPY scripts ./scripts
COPY config ./config
COPY dataset ./dataset
COPY models ./models
USER cctv
EXPOSE 8010
CMD ["uv", "run", "--no-sync", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8010"]

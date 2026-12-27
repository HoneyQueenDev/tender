FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md sec_downloader.py ./
COPY src ./src

RUN pip install --upgrade pip && pip install .

# Carpeta persistente para descargas SEC y cache de edgartools
VOLUME ["/app/downloads", "/app/.cache"]

ENTRYPOINT ["python", "sec_downloader.py"]
CMD ["watch", "--days", "365", "--exchange", "NYSE", "Nasdaq", "-o", "/app/downloads/live_odd_lot", "--site-dir", "/app/docs"]

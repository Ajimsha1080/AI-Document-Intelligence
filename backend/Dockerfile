FROM python:3.12-slim

WORKDIR /app

# System dependencies (no external analytics/telemetry)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    fonts-dejavu-core \
    libgomp1 \
    tesseract-ocr \
    tesseract-ocr-ara \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/* \
    && tesseract --list-langs | grep -q ara || (echo "ERROR: tesseract-ocr-ara missing!" && exit 1)

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The embedding model is baked in at build time: nothing is downloaded at runtime
ENV DOCS_EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
ENV FASTEMBED_CACHE_DIR=/opt/fastembed
COPY scripts/download_models.py scripts/download_models.py
RUN python scripts/download_models.py

COPY . .

RUN useradd --system --uid 10001 app \
    && mkdir -p /data/sovereign_storage \
    && chown -R app /data /app /opt/fastembed
USER app

ENV STRICT_LOCAL_ONLY=true
ENV PYTHONUNBUFFERED=1
ENV HF_HUB_OFFLINE=1

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

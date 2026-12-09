FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DADOS_DIR=/data \
    PORTA=5050 \
    TZ=America/Sao_Paulo

WORKDIR /app
# OCR para contas em PDF que são só imagem (ex.: conta de luz)
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-por \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd -m app && mkdir -p /data && chown -R app:app /data
USER app

VOLUME ["/data"]
EXPOSE 5050

# 1 worker: o SQLite trabalha melhor com um único processo escrevendo
CMD ["sh", "-c", "gunicorn -w 1 --threads 4 -b 0.0.0.0:${PORTA} --timeout 120 app:app"]

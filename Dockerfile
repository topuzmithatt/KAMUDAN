FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PDF_SERVER_ENABLED=true \
    PDF_SERVER_HOST=0.0.0.0 \
    PDF_SERVER_PORT=8765

WORKDIR /app

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt

COPY kamudan ./kamudan
COPY data/nitelik_*.csv data/tr_locations.json ./data/

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=3)" || exit 1

CMD ["python", "-m", "kamudan.bot"]


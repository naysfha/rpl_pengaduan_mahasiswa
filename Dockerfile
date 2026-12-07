FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py logic.py ./
COPY templates ./templates
# folder data untuk SQLite (mount volume ke /data supaya data tidak hilang), jalan sebagai non-root
RUN useradd --system --no-create-home appuser && mkdir /data && chown appuser /data
USER appuser
ENV APP_ENV=production DB_PATH=/data/pengaduan.db TRUST_PROXY=1
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8000'))"
# 1 worker + banyak thread: SQLite aman, dan pembatas login tetap akurat
CMD ["sh", "-c", "gunicorn -b 0.0.0.0:${PORT:-8000} --workers 1 --threads 4 app:app"]

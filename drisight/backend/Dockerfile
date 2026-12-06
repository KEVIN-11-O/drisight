# DRisight API container. Build from the REPOSITORY ROOT so the website is included:
#   docker build -f backend/Dockerfile -t drisight .
#   docker run -p 8000:8000 -e DATABASE_URL=... drisight
# Works on Render (Docker runtime), Hugging Face Spaces (set PORT=7860), Railway, Fly.io, etc.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8000
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/backend
COPY backend/requirements.txt .
RUN pip install -r requirements.txt

COPY backend/ /srv/backend/
COPY frontend/ /srv/frontend/
RUN useradd -m app && chown -R app /srv
USER app

EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*'"]

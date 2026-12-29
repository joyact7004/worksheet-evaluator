FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements-backend.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements-backend.txt \
    && groupadd --system alc \
    && useradd --system --gid alc alc \
    && mkdir -p /app/backend-data \
    && chown alc:alc /app/backend-data

COPY --chown=alc:alc backend/ ./backend/
COPY --chown=alc:alc skills/ ./skills/
COPY --chown=alc:alc worksheet_heading.schema.json ./

USER alc
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]

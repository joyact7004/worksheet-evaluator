FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements-backend.txt ./
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements-backend.txt \
    && groupadd --system alc \
    && useradd --system --gid alc alc \
    && mkdir -p /app/backend-data \
    && chown alc:alc /app/backend-data

COPY --chown=alc:alc backend/ ./backend/
COPY --chown=alc:alc skills/ ./skills/
COPY --chown=alc:alc worksheet_heading.schema.json ./

USER alc
RUN python -c "from io import BytesIO; from PIL import Image, ImageDraw, ImageFont; from backend.school import read_roll; image=Image.new('RGB',(700,125),'white'); ImageDraw.Draw(image).text((30,20),'Roll No: 007',fill='black',font=ImageFont.load_default(size=48)); buf=BytesIO(); image.save(buf,'PNG'); assert read_roll(buf.getvalue())[0]=='007', 'English roll OCR smoke check failed'"
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]

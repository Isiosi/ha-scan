FROM python:3.13-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-osd tesseract-ocr-deu tesseract-ocr-eng \
      tesseract-ocr-fra tesseract-ocr-ita qpdf poppler-utils \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /
RUN pip install --no-cache-dir -r /requirements.txt

COPY app /app
WORKDIR /app
ENV PYTHONUNBUFFERED=1
CMD ["python", "server.py"]

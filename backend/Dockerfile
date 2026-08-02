FROM python:3.11-slim

# System-Bibliotheken fuer opencv-python-headless / onnxruntime / pillow
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 libgomp1 libjpeg62-turbo zlib1g \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Modelle werden beim Start heruntergeladen (persistiert im Volume assets/)
RUN chmod +x docker-entrypoint.sh

EXPOSE 8001
ENTRYPOINT ["./docker-entrypoint.sh"]

# Built from the repository root (see docker-compose.yml): the API imports ingestion/ and retrieval/.

# Stage 1: build the React UI (#87). Only its static files reach the final image: no Node in production.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# Stage 2: the API, which also serves the UI's files under /app/.
FROM python:3.12-slim
WORKDIR /srv
# CPU-only PyTorch for the embedding model; the default wheel bundles GPU libraries the API doesn't use.
# Tesseract, for OCR of scanned pages in uploads (#85). English; add tesseract-ocr-hin etc. for more languages.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
COPY api/requirements.txt api-requirements.txt
COPY ingestion/requirements.txt ingestion-requirements.txt
RUN pip install --no-cache-dir -r api-requirements.txt -r ingestion-requirements.txt
COPY api/app ./app
COPY ingestion ./ingestion
COPY retrieval ./retrieval
COPY --from=web /web/dist ./web/dist
ENV WEB_DIST=/srv/web/dist
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]

# SAMANVAY: one image for the web app and the worker. Build from samanvay/:  docker build -f deploy/Dockerfile .
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SAMANVAY_DB=/data/samanvay.db
WORKDIR /app

# wheels only: no compilers in the image. --no-deps: requirements.txt lists every transitive dependency itself
# (opencv-python-headless stands in for rapidocr's declared opencv-python, which needs libGL)
COPY requirements.txt .
RUN pip install --only-binary=:all: --no-deps -r requirements.txt

COPY samanvay/ samanvay/
COPY rules/ rules/
COPY tools/ tools/
COPY deploy/backup.sh deploy/backup.sh
COPY tests/fixtures/synth_v1/ tests/fixtures/synth_v1/
COPY LICENSE NOTICE README.md ./

RUN useradd --system --uid 10001 --home /app app \
 && mkdir -p /data /backups && chown app:app /data /backups && chmod 0755 deploy/backup.sh
USER app
EXPOSE 8000
CMD ["python", "-m", "samanvay", "serve", "--host", "0.0.0.0", "--port", "8000"]

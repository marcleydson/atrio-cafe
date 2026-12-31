FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ATRIO_ONLINE=1 DATABASE_PATH=/data/atrio.db PORT=8080
WORKDIR /app
COPY requirements.txt requirements-backup.txt ./
COPY intelligence/requirements-intelligence.txt ./requirements-intelligence.txt
RUN pip install --no-cache-dir -r requirements.txt
RUN python -m venv /opt/atrio-intelligence \
    && /opt/atrio-intelligence/bin/pip install --no-cache-dir -r requirements-intelligence.txt
RUN python -m venv /opt/atrio-backup \
    && /opt/atrio-backup/bin/pip install --no-cache-dir -r requirements-backup.txt
COPY app.py atrio2.py balcao.py backup_offsite.py backup_worker.py catalog_media.py review_catalog.py thermal_receipt.py cash_adjustments.py email_receipts.py ./
COPY intelligence/atrio_intelligence.py intelligence/worker.py ./intelligence/
COPY static ./static
COPY templates ./templates
EXPOSE 8080
CMD ["python", "app.py"]

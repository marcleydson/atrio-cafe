FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ATRIO_ONLINE=1 DATABASE_PATH=/data/atrio.db PORT=8080
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py atrio2.py balcao.py ./
COPY static ./static
COPY templates ./templates
EXPOSE 8080
CMD ["python", "app.py"]

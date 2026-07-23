FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# База состояния хранится в томе /app/data
VOLUME ["/app/data"]

CMD ["python", "-m", "app.main"]

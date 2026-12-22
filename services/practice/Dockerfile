FROM python:3.11-slim

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*

COPY services/practice/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY shared /app/shared
COPY services/practice /app/services/practice

ENV PYTHONPATH=/app
EXPOSE 8005
CMD ["uvicorn", "services.practice.main:app", "--host", "0.0.0.0", "--port", "8005"]

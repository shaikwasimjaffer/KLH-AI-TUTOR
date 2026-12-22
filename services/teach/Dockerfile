FROM python:3.11-slim

WORKDIR /app
COPY services/teach/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY shared /app/shared
COPY services/teach /app/services/teach

ENV PYTHONPATH=/app
EXPOSE 8003
CMD ["uvicorn", "services.teach.main:app", "--host", "0.0.0.0", "--port", "8003"]

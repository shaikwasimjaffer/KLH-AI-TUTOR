FROM python:3.11-slim

WORKDIR /app
COPY services/auth/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY shared /app/shared
COPY services/auth /app/services/auth

ENV PYTHONPATH=/app
EXPOSE 8001
CMD ["uvicorn", "services.auth.main:app", "--host", "0.0.0.0", "--port", "8001"]

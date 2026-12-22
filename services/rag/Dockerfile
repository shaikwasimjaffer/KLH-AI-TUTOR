FROM python:3.11-slim

WORKDIR /app
COPY services/rag/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r /app/requirements.txt

# Pre-download embedding model so offline mode works with zero internet
ENV HF_HOME=/opt/hf_cache
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY shared /app/shared
COPY services/rag /app/services/rag

ENV PYTHONPATH=/app
EXPOSE 8002
CMD ["uvicorn", "services.rag.main:app", "--host", "0.0.0.0", "--port", "8002"]

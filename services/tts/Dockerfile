FROM python:3.11-slim

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl espeak-ng ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Piper offline TTS binary + lightweight English voice (if architecture matches)
RUN mkdir -p /opt/piper && ( \
    curl -fsSL https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_x86_64.tar.gz \
    | tar -xz -C /opt && ln -sf /opt/piper/piper /usr/local/bin/piper && \
    curl -fsSL -o /opt/piper/en_US-lessac-medium.onnx \
      https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx && \
    curl -fsSL -o /opt/piper/en_US-lessac-medium.onnx.json \
      https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json \
    || echo "Piper optional download skipped; espeak-ng fallback active" )

COPY services/tts/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY shared /app/shared
COPY services/tts /app/services/tts

ENV PYTHONPATH=/app
EXPOSE 8004
CMD ["uvicorn", "services.tts.main:app", "--host", "0.0.0.0", "--port", "8004"]

FROM python:3.11-slim

# System deps: libav (PyAV), libsndfile (soundfile), ffmpeg (pedalboard)
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libavcodec-dev \
        libavformat-dev \
        libavutil-dev \
        libswresample-dev \
        libsndfile1 \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python deps
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy service source
COPY . /app/services/exporter/

# Create non-root user
RUN useradd -u 10007 -m exporter
RUN mkdir -p /tmp/exporter_out /tmp/separator_out \
    && chown -R exporter:exporter /tmp/exporter_out /tmp/separator_out /app

USER exporter

# gRPC | REST/SSE | Prometheus
EXPOSE 50056 8087 9097

ENV PYTHONPATH=/app
CMD ["python", "-m", "services.exporter.main"]

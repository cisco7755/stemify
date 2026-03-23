FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libsndfile1 \
        build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . /app/services/orchestrator/

RUN useradd -u 10008 -m orchestrator \
    && chown -R orchestrator:orchestrator /app

USER orchestrator

# gRPC | REST/WS | Prometheus
EXPOSE 50057 8088 9098

ENV PYTHONPATH=/app
CMD ["python", "-m", "services.orchestrator.main"]

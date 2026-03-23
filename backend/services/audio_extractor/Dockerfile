FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    ffmpeg \
    libavcodec-dev \
    libavformat-dev \
    libavutil-dev \
    libswresample-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy service
COPY . /app/services/audio_extractor/

# Generate proto stubs at build time
RUN python -m grpc_tools.protoc \
    --proto_path=/app/services/audio_extractor/proto \
    --python_out=/app/services/audio_extractor \
    --grpc_python_out=/app/services/audio_extractor \
    /app/services/audio_extractor/proto/extractor.proto

# Non-root user
RUN useradd -u 10003 -m extractor
USER extractor

EXPOSE 50053 8083 9093

CMD ["python", "-m", "services.audio_extractor.main"]

FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y gcc libsndfile1 && rm -rf /var/lib/apt/lists/*

COPY services/audio_modifier/requirements.txt /tmp/am_req.txt
RUN pip install --no-cache-dir -r /tmp/am_req.txt

COPY services/audio_modifier/ /app/services/audio_modifier/

RUN python -m grpc_tools.protoc \
    --proto_path=/app/services/audio_modifier/proto \
    --python_out=/app/services/audio_modifier \
    --grpc_python_out=/app/services/audio_modifier \
    /app/services/audio_modifier/proto/modifier.proto

RUN useradd -u 10005 -m modifier
USER modifier

EXPOSE 50055 8085 9095
CMD ["python", "-m", "services.audio_modifier.main"]

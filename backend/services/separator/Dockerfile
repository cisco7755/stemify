FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y ffmpeg gcc && rm -rf /var/lib/apt/lists/*

COPY services/separator/requirements.txt /tmp/sep_req.txt
RUN pip install --no-cache-dir -r /tmp/sep_req.txt

COPY app/ /app/app/
COPY services/separator/ /app/services/separator/

RUN python -m grpc_tools.protoc \
    --proto_path=/app/services/separator/proto \
    --python_out=/app/services/separator \
    --grpc_python_out=/app/services/separator \
    /app/services/separator/proto/separator.proto

RUN useradd -u 10001 -m separator
USER separator

EXPOSE 50051 8081 9091
CMD ["python", "-m", "services.separator.main"]

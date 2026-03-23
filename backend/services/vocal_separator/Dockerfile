FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y ffmpeg gcc && rm -rf /var/lib/apt/lists/*

COPY services/vocal_separator/requirements.txt /tmp/vs_req.txt
RUN pip install --no-cache-dir -r /tmp/vs_req.txt

COPY app/ /app/app/
COPY services/vocal_separator/ /app/services/vocal_separator/

RUN python -m grpc_tools.protoc \
    --proto_path=/app/services/vocal_separator/proto \
    --python_out=/app/services/vocal_separator \
    --grpc_python_out=/app/services/vocal_separator \
    /app/services/vocal_separator/proto/vocal_separator.proto

RUN useradd -u 10004 -m vocalsep
USER vocalsep

EXPOSE 50054 8084 9094
CMD ["python", "-m", "services.vocal_separator.main"]

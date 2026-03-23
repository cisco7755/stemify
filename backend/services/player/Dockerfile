FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y gcc libsndfile1 && rm -rf /var/lib/apt/lists/*

COPY services/player/requirements.txt /tmp/player_req.txt
RUN pip install --no-cache-dir -r /tmp/player_req.txt

COPY services/player/ /app/services/player/

RUN useradd -u 10006 -m player
USER player

EXPOSE 8086 9096
CMD ["python", "-m", "services.player.main"]

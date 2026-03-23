#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
#  StemSplit — full system start
#  Starts: existing backend (8000) + 7 microservices + frontend (5173)
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
LOG_DIR="$ROOT/.logs"
mkdir -p "$LOG_DIR"

GREEN='\033[0;32m'; CYAN='\033[0;36m'; YELLOW='\033[1;33m'
RED='\033[0;31m';   RESET='\033[0m';   BOLD='\033[1m'
log()  { echo -e "${CYAN}[start]${RESET} $*"; }
warn() { echo -e "${YELLOW}[ warn]${RESET} $*"; }

# All ports
ALL_PORTS=(5173 8000 8081 8083 8084 8085 8086 8087 8088
           9091 9093 9094 9095 9096 9097 9098
           50053 50054 50055 50056 50057 50058)

log "Freeing ports…"
for PORT in "${ALL_PORTS[@]}"; do
  P=$(lsof -ti :"$PORT" 2>/dev/null) || true
  if [ -n "$P" ]; then
    warn "  Freeing port $PORT (pid $P)"
    echo "$P" | xargs kill -9 2>/dev/null || true
    sleep 0.2
  fi
done
echo ""

ALL_PIDS=()
PYTHON="${PYTHON:-python3}"

start_svc() {
  local NAME="$1"; shift
  "$@" >> "$LOG_DIR/$NAME.log" 2>&1 &
  local PID=$!
  ALL_PIDS+=("$PID")
  printf "${GREEN}[  ok ]${RESET}  %-28s  pid %-7s  log .logs/%s.log\n" "$NAME" "$PID" "$NAME"
}

echo -e "${BOLD}Starting StemSplit services…${RESET}\n"

# 0. Redis (required by all microservices for state/checkpointing)
if ! redis-cli ping > /dev/null 2>&1; then
  log "Redis (port 6379)"
  redis-server --daemonize yes --port 6379 --logfile "$LOG_DIR/redis.log"
  sleep 0.5
  if redis-cli ping > /dev/null 2>&1; then
    printf "${GREEN}[  ok ]${RESET}  %-28s  log .logs/redis.log\n" "redis"
  else
    warn "Redis failed to start — services may degrade"
  fi
else
  printf "${GREEN}[  ok ]${RESET}  %-28s  (already running)\n" "redis"
fi

# 1. Existing FastAPI backend (port 8000)
log "Backend — main API (port 8000)"
cd "$BACKEND"
start_svc "backend-main" $PYTHON -m uvicorn app.main:app \
  --host 0.0.0.0 --port 8000 --reload --log-level warning

# 2. Orchestrator (REST 8088 / gRPC 50057)
log "Orchestrator (port 8088)"
start_svc "orchestrator" $PYTHON -m services.orchestrator.main

# 3. Separator (REST 8081 / gRPC 50058)
log "Separator (port 8081)"
start_svc "separator" $PYTHON -m services.separator.main

# 4. Vocal Separator (REST 8084 / gRPC 50054)
log "Vocal Separator (port 8084)"
start_svc "vocal-separator" $PYTHON -m services.vocal_separator.main

# 5. Audio Extractor (REST 8083 / gRPC 50053)
log "Audio Extractor (port 8083)"
start_svc "audio-extractor" $PYTHON -m services.audio_extractor.main

# 6. Audio Modifier (REST 8085 / gRPC 50055)
log "Audio Modifier (port 8085)"
start_svc "audio-modifier" $PYTHON -m services.audio_modifier.main

# 7. Player (REST + WS 8086)
log "Player (port 8086)"
start_svc "player" $PYTHON -m services.player.main

# 8. Exporter (REST+SSE 8087 / gRPC 50056)
log "Exporter (port 8087)"
start_svc "exporter" $PYTHON -m services.exporter.main

# 9. Frontend (port 5173)
log "Frontend — Vite (port 5173)"
cd "$FRONTEND"
start_svc "frontend" npm run dev -- --host 0.0.0.0

echo ""
echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo -e "  ${GREEN}App${RESET}              http://localhost:5173"
echo -e "  ${GREEN}Backend API${RESET}      http://localhost:8000/docs"
echo -e "  ${CYAN}Orchestrator${RESET}     http://localhost:8088"
echo -e "  ${CYAN}Separator${RESET}        http://localhost:8081"
echo -e "  ${CYAN}Vocal Separator${RESET}  http://localhost:8084"
echo -e "  ${CYAN}Audio Extractor${RESET}  http://localhost:8083"
echo -e "  ${CYAN}Audio Modifier${RESET}   http://localhost:8085"
echo -e "  ${CYAN}Player${RESET}           http://localhost:8086"
echo -e "  ${CYAN}Exporter${RESET}         http://localhost:8087"
echo -e "${BOLD}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${RESET}"
echo ""
echo "  Logs: .logs/<service>.log   (e.g. tail -f .logs/backend-main.log)"
echo "  Press Ctrl+C to stop everything"
echo ""

cleanup() {
  echo ""
  warn "Stopping all services…"
  for PID in "${ALL_PIDS[@]}"; do
    kill "$PID" 2>/dev/null || true
  done
  for PORT in "${ALL_PORTS[@]}"; do
    S=$(lsof -ti :"$PORT" 2>/dev/null) || true
    [ -n "$S" ] && echo "$S" | xargs kill -9 2>/dev/null || true
  done
  echo -e "${GREEN}All stopped.${RESET}"
  exit 0
}

trap cleanup INT TERM
wait

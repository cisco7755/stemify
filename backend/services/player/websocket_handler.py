"""
WebSocket handler: accepts control messages (play/pause/seek/volume/mute),
streams playback state and audio chunk URLs back to the browser.
"""
import asyncio
import json
import logging
import time
from typing import Dict, Optional

from fastapi import WebSocket, WebSocketDisconnect
import numpy as np
import soundfile as sf
import io

from .models import PlaybackSession, SessionState, PlaybackCommand, StemBufferEntry
from .barrier import BarrierManager
from .chunk_store import load_chunk_async, mix_stems
from .observability import active_sessions, ws_connections, playback_latency, chunks_served

logger = logging.getLogger(__name__)

# Global session registry
_sessions: Dict[str, PlaybackSession] = {}
_barrier_manager: Optional[BarrierManager] = None


def set_barrier_manager(bm: BarrierManager) -> None:
    global _barrier_manager
    _barrier_manager = bm


def register_session(session: PlaybackSession) -> None:
    _sessions[session.session_id] = session
    active_sessions.inc()


def get_session(session_id: str) -> Optional[PlaybackSession]:
    return _sessions.get(session_id)


async def handle_websocket(websocket: WebSocket, session_id: str, job_id: str):
    """
    Main WebSocket handler for a playback session.
    Protocol:
      Client -> Server: JSON control messages {cmd, ...params}
      Server -> Client: JSON state updates OR binary PCM frames
    """
    await websocket.accept()
    ws_connections.inc()

    session = _sessions.get(session_id)
    if not session:
        await websocket.send_json({"type": "error", "message": f"Session {session_id} not found"})
        await websocket.close()
        ws_connections.dec()
        return

    logger.info(f"[Player] WS connected: session={session_id} job={job_id}")

    playback_task: Optional[asyncio.Task] = None

    async def send_state():
        """Push current playback state to client."""
        await websocket.send_json({
            "type": "state",
            "session_id": session_id,
            "state": session.state.value,
            "current_chunk": session.current_chunk,
            "master_volume": session.master_volume,
            "stem_volumes": session.stem_volumes,
            "muted_stems": list(session.muted_stems),
            "clock_sec": _clock_now(session),
        })

    def _clock_now(s: PlaybackSession) -> float:
        if s.state != SessionState.PLAYING:
            return s.clock_offset_sec
        elapsed = (time.time() * 1000 - s.wall_start_ms) / 1000.0
        return s.clock_offset_sec + elapsed

    async def playback_loop():
        """Stream audio chunk URLs to client as each barrier is satisfied."""
        nonlocal session
        t_play_start = time.perf_counter()
        first_chunk_sent = False

        while session.state == SessionState.PLAYING:
            chunk_index = session.current_chunk
            expected = set(session.expected_stems)

            # Wait for barrier
            barrier = await _barrier_manager.wait_for_chunk(
                session_id, chunk_index, expected
            )

            if barrier is None:
                logger.warning(f"[Player] no data for chunk {chunk_index}, ending playback")
                break

            if not first_chunk_sent:
                latency_ms = (time.perf_counter() - t_play_start) * 1000
                playback_latency.observe(latency_ms)
                first_chunk_sent = True

            # Send chunk URLs to client
            chunk_info = {
                "type": "chunk",
                "chunk_index": chunk_index,
                "stems": {}
            }
            for stem_id, entry in barrier.arrived_stems.items():
                vol = session.stem_volumes.get(stem_id, 1.0)
                muted = stem_id in session.muted_stems
                chunk_info["stems"][stem_id] = {
                    "storage_ref": entry.storage_ref,
                    "start_time_sec": entry.start_time_sec,
                    "duration_sec": entry.duration_sec,
                    "sample_rate": entry.sample_rate,
                    "channels": entry.channels,
                    "volume": vol,
                    "muted": muted,
                }

            try:
                await websocket.send_json(chunk_info)
                chunks_served.inc()
            except Exception as e:
                logger.warning(f"[Player] send error: {e}")
                break

            # Advance clock
            any_entry = next(iter(barrier.arrived_stems.values()))
            session.current_chunk += 1
            session.clock_offset_sec = any_entry.start_time_sec + any_entry.duration_sec

            # Check if last chunk
            if any(e.is_last for e in barrier.arrived_stems.values()):
                session.state = SessionState.ENDED
                await websocket.send_json({"type": "ended"})
                break

            # Cleanup barrier to free memory
            _barrier_manager.cleanup_chunk(session_id, chunk_index)

            await asyncio.sleep(0)  # yield to event loop

    try:
        await send_state()

        async for raw in websocket.iter_text():
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue

            cmd = msg.get("cmd", "")

            if cmd == PlaybackCommand.PLAY:
                if session.state != SessionState.PLAYING:
                    session.state = SessionState.PLAYING
                    session.wall_start_ms = time.time() * 1000
                    if playback_task and not playback_task.done():
                        playback_task.cancel()
                    playback_task = asyncio.create_task(playback_loop())
                await send_state()

            elif cmd == PlaybackCommand.PAUSE:
                session.clock_offset_sec = _clock_now(session)
                session.state = SessionState.PAUSED
                if playback_task:
                    playback_task.cancel()
                await send_state()

            elif cmd == PlaybackCommand.STOP:
                session.state = SessionState.IDLE
                session.current_chunk = 0
                session.clock_offset_sec = 0.0
                if playback_task:
                    playback_task.cancel()
                await send_state()

            elif cmd == PlaybackCommand.SEEK:
                target_sec = float(msg.get("position_sec", 0))
                session.clock_offset_sec = target_sec
                session.state = SessionState.PAUSED
                if playback_task:
                    playback_task.cancel()
                # Find chunk_index for target_sec (approximate from first stem's durations)
                # Simple estimate: assume uniform chunk duration
                session.current_chunk = 0  # Let barrier manager handle
                await send_state()

            elif cmd == PlaybackCommand.SET_VOLUME:
                session.master_volume = float(msg.get("volume", 1.0))
                await send_state()

            elif cmd == PlaybackCommand.MUTE:
                stem_id = msg.get("stem_id")
                if stem_id:
                    session.muted_stems.add(stem_id)
                else:
                    session.master_volume = 0.0
                await send_state()

            elif cmd == PlaybackCommand.UNMUTE:
                stem_id = msg.get("stem_id")
                if stem_id:
                    session.muted_stems.discard(stem_id)
                else:
                    session.master_volume = 1.0
                await send_state()

            elif cmd == PlaybackCommand.SET_STEM_VOLUME:
                stem_id = msg.get("stem_id")
                volume = float(msg.get("volume", 1.0))
                if stem_id:
                    session.stem_volumes[stem_id] = volume
                await send_state()

    except WebSocketDisconnect:
        logger.info(f"[Player] WS disconnected: session={session_id}")
    except Exception as e:
        logger.error(f"[Player] WS error: {e}")
    finally:
        if playback_task and not playback_task.done():
            playback_task.cancel()
        ws_connections.dec()
        logger.info(f"[Player] session {session_id} WS closed")

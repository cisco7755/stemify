"""
Barrier synchronization: collects stem chunks for each chunk_index,
releases to playback only when all expected stems have arrived OR timeout.
"""
import asyncio
import logging
import time
from typing import Dict, Optional, Set

from .models import ChunkBarrier, StemBufferEntry, PlaybackSession

logger = logging.getLogger(__name__)


class BarrierManager:

    def __init__(self, sync_release_timeout_ms: int = 500):
        self.timeout_ms = sync_release_timeout_ms
        # session_id -> chunk_index -> ChunkBarrier
        self._barriers: Dict[str, Dict[int, ChunkBarrier]] = {}
        # Futures to signal when barrier is released
        self._release_events: Dict[str, Dict[int, asyncio.Event]] = {}

    def _ensure_session(self, session_id: str) -> None:
        if session_id not in self._barriers:
            self._barriers[session_id] = {}
            self._release_events[session_id] = {}

    def register_chunk(
        self,
        session_id: str,
        chunk_index: int,
        stem_id: str,
        entry: StemBufferEntry,
        expected_stems: Set[str],
    ) -> bool:
        """
        Register arrival of a stem chunk.
        Returns True if the barrier is now satisfied (all stems arrived).
        """
        self._ensure_session(session_id)

        if chunk_index not in self._barriers[session_id]:
            self._barriers[session_id][chunk_index] = ChunkBarrier(
                chunk_index=chunk_index,
                expected_stems=set(expected_stems),
            )
            self._release_events[session_id][chunk_index] = asyncio.Event()

        barrier = self._barriers[session_id][chunk_index]
        barrier.arrived_stems[stem_id] = entry

        if barrier.is_satisfied:
            event = self._release_events[session_id].get(chunk_index)
            if event:
                event.set()
            logger.debug(f"[Barrier] session={session_id} chunk={chunk_index} satisfied "
                        f"({len(barrier.arrived_stems)}/{len(barrier.expected_stems)} stems)")
            return True

        return False

    async def wait_for_chunk(
        self,
        session_id: str,
        chunk_index: int,
        expected_stems: Set[str],
    ) -> Optional[ChunkBarrier]:
        """
        Wait until all stems for chunk_index arrive or timeout.
        Returns the ChunkBarrier or None on timeout.
        """
        self._ensure_session(session_id)

        if chunk_index not in self._barriers[session_id]:
            self._barriers[session_id][chunk_index] = ChunkBarrier(
                chunk_index=chunk_index,
                expected_stems=set(expected_stems),
            )
            self._release_events[session_id][chunk_index] = asyncio.Event()

        barrier = self._barriers[session_id][chunk_index]
        event = self._release_events[session_id][chunk_index]

        if barrier.is_satisfied:
            return barrier

        # Wait with timeout
        timeout_sec = self.timeout_ms / 1000.0
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout_sec)
        except asyncio.TimeoutError:
            logger.warning(
                f"[Barrier] timeout on session={session_id} chunk={chunk_index} "
                f"arrived={set(barrier.arrived_stems.keys())} "
                f"missing={barrier.expected_stems - set(barrier.arrived_stems.keys())}"
            )
            # Return partial barrier (play what we have)
            return barrier if barrier.arrived_stems else None

        return barrier

    def get_barrier(self, session_id: str, chunk_index: int) -> Optional[ChunkBarrier]:
        return self._barriers.get(session_id, {}).get(chunk_index)

    def cleanup_chunk(self, session_id: str, chunk_index: int) -> None:
        if session_id in self._barriers:
            self._barriers[session_id].pop(chunk_index, None)
        if session_id in self._release_events:
            self._release_events[session_id].pop(chunk_index, None)

    def cleanup_session(self, session_id: str) -> None:
        self._barriers.pop(session_id, None)
        self._release_events.pop(session_id, None)

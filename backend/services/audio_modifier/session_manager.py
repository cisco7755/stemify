"""
Session lifecycle: create, apply delta, manage config transitions at chunk boundaries.
"""
import hashlib
import json
import logging
import time
from typing import Dict, Optional

from .models import Session, SessionStatus, ConfigSnapshot, StemConfig, EQBandConfig

logger = logging.getLogger(__name__)

_sessions: Dict[str, Session] = {}


def create_session(session_id: str, job_id: str, initial_config: ConfigSnapshot) -> Session:
    session = Session(
        session_id=session_id,
        job_id=job_id,
        config=initial_config,
    )
    _sessions[session_id] = session
    logger.info(f"[SessionManager] created session {session_id} for job {job_id}")
    return session


def get_session(session_id: str) -> Optional[Session]:
    return _sessions.get(session_id)


def get_session_by_job(job_id: str) -> Optional[Session]:
    for s in _sessions.values():
        if s.job_id == job_id:
            return s
    return None


def apply_delta(session_id: str, stem_id: str, field: str, value: str,
                current_chunk: int) -> Optional[str]:
    """
    Apply a config delta to a session.
    Changes are staged as pending_config and applied at next chunk boundary.
    Returns new config_hash or None on error.
    """
    session = _sessions.get(session_id)
    if not session:
        logger.warning(f"[SessionManager] session {session_id} not found")
        return None

    # Clone current config
    new_stems = {sid: StemConfig(**vars(cfg)) for sid, cfg in session.config.stems.items()}

    if stem_id not in new_stems:
        new_stems[stem_id] = StemConfig(stem_id=stem_id)

    cfg = new_stems[stem_id]

    # Apply field update
    try:
        if field == "gain_db":
            cfg.gain_db = float(value)
        elif field == "muted":
            cfg.muted = value.lower() in ("true", "1", "yes")
        elif field == "pan":
            cfg.pan = float(value)
        elif field == "pitch_semitones":
            cfg.pitch_semitones = float(value)
        elif field == "tempo_factor":
            cfg.tempo_factor = float(value)
        elif field == "preserve_formants":
            cfg.preserve_formants = value.lower() in ("true", "1", "yes")
        elif field == "reverb_mix":
            cfg.reverb_mix = float(value)
        elif field == "delay_time_ms":
            cfg.delay_time_ms = float(value)
        elif field == "delay_feedback":
            cfg.delay_feedback = float(value)
        else:
            logger.warning(f"[SessionManager] unknown field: {field}")
            return None
    except (ValueError, TypeError) as e:
        logger.error(f"[SessionManager] invalid value for {field}: {value} — {e}")
        return None

    new_hash = ConfigSnapshot.compute_hash(new_stems)
    new_snapshot = ConfigSnapshot(config_hash=new_hash, stems=new_stems)

    # Stage as pending; apply at next chunk boundary
    session.pending_config = new_snapshot
    session.transition_chunk = current_chunk + 1
    logger.info(f"[SessionManager] delta staged: {session_id}/{stem_id}.{field}={value} -> apply at chunk {session.transition_chunk}")

    return new_hash


def get_active_config(session_id: str, chunk_index: int) -> Optional[ConfigSnapshot]:
    """Returns the config that should be used for this chunk index."""
    session = _sessions.get(session_id)
    if not session:
        return None

    if (session.pending_config is not None and
            session.transition_chunk is not None and
            chunk_index >= session.transition_chunk):
        # Promote pending to active
        session.config = session.pending_config
        session.pending_config = None
        session.transition_chunk = None
        logger.info(f"[SessionManager] config transition applied at chunk {chunk_index} for session {session_id}")

    return session.config


def close_session(session_id: str) -> None:
    session = _sessions.pop(session_id, None)
    if session:
        session.status = SessionStatus.CLOSED
        logger.info(f"[SessionManager] closed session {session_id}")

import os
import struct
import logging
from enum import Enum
from typing import Tuple

logger = logging.getLogger(__name__)


class ValidationResult(str, Enum):
    VALID = "valid"
    INVALID_FORMAT = "invalid_format"
    TOO_LARGE = "too_large"
    CORRUPTED = "corrupted"
    DRM_PROTECTED = "drm_protected"


# Magic byte signatures for supported formats
MAGIC_SIGNATURES = {
    b'\xff\xfb': 'mp3',        # MP3 frame sync
    b'\xff\xf3': 'mp3',
    b'\xff\xf2': 'mp3',
    b'\xff\xfa': 'mp3',
    b'fLaC': 'flac',           # FLAC
    b'OggS': 'ogg',            # OGG/Opus/Vorbis
    b'RIFF': 'wav',            # WAV (check WAVE at offset 8)
    b'ID3\x03': 'mp3',         # MP3 with ID3v2
    b'ID3\x04': 'mp3',
    b'\x1aE\xdf\xa3': 'mkv',   # MKV/WebM
}

# ftyp box brands for MP4/M4A/MOV
MP4_BRANDS = {b'M4A ', b'M4V ', b'mp41', b'mp42', b'isom', b'iso2',
              b'avc1', b'qt  ', b'MSNV', b'f4v ', b'dash'}


def _check_magic(header: bytes) -> bool:
    # MP3 frame sync
    if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
        return True
    # ID3 tag
    if header[:3] == b'ID3':
        return True
    # FLAC
    if header[:4] == b'fLaC':
        return True
    # OGG
    if header[:4] == b'OggS':
        return True
    # WAV: RIFF....WAVE
    if header[:4] == b'RIFF' and len(header) >= 12 and header[8:12] == b'WAVE':
        return True
    # MKV/WebM
    if header[:4] == b'\x1a\x45\xdf\xa3':
        return True
    # MP4/M4A: ftyp box at offset 4
    if len(header) >= 8 and header[4:8] == b'ftyp':
        brand = header[8:12] if len(header) >= 12 else b''
        if brand in MP4_BRANDS or True:  # any ftyp is potentially valid
            return True
    # AVI
    if header[:4] == b'RIFF' and len(header) >= 12 and header[8:12] == b'AVI ':
        return True
    # AIFF
    if header[:4] == b'FORM' and len(header) >= 12 and header[8:12] in (b'AIFF', b'AIFC'):
        return True
    return False


def _check_drm(path: str) -> bool:
    """Basic DRM detection: look for encryption markers."""
    try:
        with open(path, 'rb') as f:
            header = f.read(64)
        # iTunes FairPlay DRM marker
        if b'drms' in header or b'sinf' in header:
            return True
        # WMA DRM
        if b'ASF_Content_Encryption_Object' in header:
            return True
    except Exception:
        pass
    return False


def validate_upload(path: str, max_size_bytes: int = 2 * 1024 * 1024 * 1024) -> Tuple[ValidationResult, str]:
    """
    Validate an uploaded media file.
    Returns (result, message).
    """
    if not os.path.exists(path):
        return ValidationResult.INVALID_FORMAT, "File not found"

    # Size check
    size = os.path.getsize(path)
    if size == 0:
        return ValidationResult.CORRUPTED, "File is empty"
    if size > max_size_bytes:
        return ValidationResult.TOO_LARGE, f"File size {size} exceeds limit {max_size_bytes}"

    # Magic bytes
    try:
        with open(path, 'rb') as f:
            header = f.read(16)
        if not _check_magic(header):
            return ValidationResult.INVALID_FORMAT, f"Unrecognized file format (magic: {header[:8].hex()})"
    except OSError as e:
        return ValidationResult.CORRUPTED, f"Cannot read file: {e}"

    # DRM check
    if _check_drm(path):
        return ValidationResult.DRM_PROTECTED, "File appears to be DRM-protected"

    return ValidationResult.VALID, "OK"

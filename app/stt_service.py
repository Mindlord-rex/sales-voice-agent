"""Optional local Speech-to-Text via faster-whisper using raw WAV audio (no ffmpeg required)."""

from __future__ import annotations

import asyncio
import io
import os
import threading
from typing import Optional

_MODEL_LOCK = threading.Lock()
_WHISPER_MODEL = None


def _get_whisper_model():
    global _WHISPER_MODEL
    if _WHISPER_MODEL is not None:
        return _WHISPER_MODEL
    with _MODEL_LOCK:
        if _WHISPER_MODEL is None:
            from faster_whisper import WhisperModel

            size = os.getenv("WHISPER_MODEL_SIZE", "tiny")
            device = os.getenv("WHISPER_DEVICE", "cpu")
            compute = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
            _WHISPER_MODEL = WhisperModel(size, device=device, compute_type=compute)
    return _WHISPER_MODEL


def transcribe_wav_sync(wav_bytes: bytes, language_hint: Optional[str] = None) -> str:
    """Transcribe WAV audio bytes into text with low-latency beam_size=1."""
    model = _get_whisper_model()
    lang = None
    if language_hint == "English":
        lang = "en"
    elif language_hint == "Hindi":
        lang = "hi"
    segments, _ = model.transcribe(
        io.BytesIO(wav_bytes),
        language=lang,
        vad_filter=True,
        beam_size=1,
    )
    return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()


async def transcribe_wav(wav_bytes: bytes, language_hint: Optional[str] = None) -> str:
    return await asyncio.to_thread(transcribe_wav_sync, wav_bytes, language_hint)

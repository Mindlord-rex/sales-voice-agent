"""Free neural Text-to-Speech via edge-tts with sentence splitting for streaming."""

from __future__ import annotations

import re
import edge_tts

VOICE_MAP: dict[tuple[str, str], str] = {
    ("female", "English"): "en-IN-NeerjaNeural",
    ("male", "English"): "en-IN-PrabhatNeural",
    ("female", "Hindi"): "hi-IN-SwaraNeural",
    ("male", "Hindi"): "hi-IN-MadhurNeural",
    ("female", "Hinglish"): "hi-IN-SwaraNeural",
    ("male", "Hinglish"): "hi-IN-MadhurNeural",
}

# Split on sentence-ending punctuation followed by whitespace (avoiding decimals like 1.5 or 75.0)
SENTENCE_END_RE = re.compile(r"(?<!\d)([.?!।]+)(?=\s|$)")


def select_voice(agent_gender: str, language: str) -> str:
    gender_key = "male" if str(agent_gender).lower() == "male" else "female"
    lang_key = language if language in {"English", "Hindi", "Hinglish"} else "English"
    return VOICE_MAP[(gender_key, lang_key)]


def pop_complete_sentence(buffer: str) -> tuple[str | None, str]:
    """Extract the first complete sentence from buffer if available, else (None, buffer)."""
    match = SENTENCE_END_RE.search(buffer)
    if not match:
        return None, buffer
    end_idx = match.end()
    sentence = buffer[:end_idx].strip()
    rest = buffer[end_idx:].lstrip()
    if len(sentence) < 4:
        return None, buffer
    return sentence, rest


async def synthesize_speech_mp3(
    text: str,
    agent_gender: str = "female",
    language: str = "English",
) -> tuple[bytes, str]:
    """Synthesize spoken text into MP3 audio bytes using Microsoft Edge neural voices."""
    voice = select_voice(agent_gender, language)
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+8%")
    chunks: list[bytes] = []
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    return b"".join(chunks), voice

"""Real-time streaming Gemini API integration with ThinkingLevel.LOW and automatic failover."""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import AsyncGenerator, Optional

from google import genai
from google.genai import types

from app.models import EligibilityUpdate, LLMTurnResponse
from app.tts_service import pop_complete_sentence

DEFAULT_MODEL = "gemini-3.1-flash-lite"
FALLBACK_CHAIN = ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.5-flash"]
DEPRECATED_MODELS = {"gemini-2.5-flash", "gemini-2.5-flash-lite"}


class LLMConfigurationError(RuntimeError):
    """Raised when no valid Gemini API key is configured."""


def _is_retryable_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return any(tok in msg for tok in ("429", "503", "RESOURCE_EXHAUSTED", "UNAVAILABLE", "TIMEOUT", "404", "NOT_FOUND"))


def _resolve_models(model_name: Optional[str]) -> list[str]:
    env_model = os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip()
    env_fallback = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite").strip()
    primary = (model_name or env_model or DEFAULT_MODEL).strip()
    if primary in DEPRECATED_MODELS:
        primary = DEFAULT_MODEL
    candidates = [primary, env_fallback, *FALLBACK_CHAIN]
    seen: list[str] = []
    for m in candidates:
        if m and m not in DEPRECATED_MODELS and m not in seen:
            seen.append(m)
    return seen


_CLIENT_CACHE: dict[str, genai.Client] = {}


def _build_client(api_key: Optional[str]) -> genai.Client:
    resolved_key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not resolved_key or resolved_key == "your_google_ai_studio_api_key_here":
        raise LLMConfigurationError(
            "Missing GEMINI_API_KEY. Set it in .env or enter your free Google AI Studio key in the UI."
        )
    if resolved_key not in _CLIENT_CACHE:
        _CLIENT_CACHE[resolved_key] = genai.Client(
            api_key=resolved_key,
            http_options=types.HttpOptions(timeout=12000),
        )
    return _CLIENT_CACHE[resolved_key]


def _make_config(use_low_thinking: bool = True) -> types.GenerateContentConfig:
    if use_low_thinking:
        return types.GenerateContentConfig(
            temperature=0.35,
            thinking_config=types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW),
        )
    return types.GenerateContentConfig(temperature=0.35)


def parse_speech_and_state(full_text: str) -> LLMTurnResponse:
    """Parse 'SPEECH: ...\\nSTATE: {...}' (or fallback raw JSON) into LLMTurnResponse."""
    text = full_text.strip()
    if text.startswith("{"):
        return LLMTurnResponse.model_validate_json(text)

    speech = ""
    state_json_raw = "{}"

    state_match = re.search(r"(?:^|\n)STATE:\s*", text, flags=re.IGNORECASE)
    if state_match:
        speech_part = text[: state_match.start()].strip()
        state_json_raw = text[state_match.end() :].strip()
    else:
        speech_part = text

    speech = re.sub(r"^SPEECH:\s*", "", speech_part, flags=re.IGNORECASE).strip()

    # Strip accidental markdown code fences around STATE JSON.
    state_json_raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", state_json_raw, flags=re.IGNORECASE).strip()
    brace_start = state_json_raw.find("{")
    brace_end = state_json_raw.rfind("}")
    if brace_start != -1 and brace_end != -1:
        state_json_raw = state_json_raw[brace_start : brace_end + 1]

    parsed_state: dict = {}
    try:
        parsed_state = json.loads(state_json_raw)
    except json.JSONDecodeError:
        parsed_state = {}

    # Detect Hindi script as a safe fallback for TTS voice selection if omitted.
    has_devanagari = bool(re.search(r"[\u0900-\u097F]", speech))
    active_lang = parsed_state.get("active_language") or ("Hindi" if has_devanagari else "English")
    if active_lang not in {"English", "Hindi", "Hinglish"}:
        active_lang = "Hindi" if has_devanagari else "English"

    raw_updates = parsed_state.get("state_updates") or {}
    try:
        updates = EligibilityUpdate.model_validate(raw_updates)
    except Exception:  # noqa: BLE001
        updates = EligibilityUpdate()

    special_intent = parsed_state.get("special_intent") or "none"
    return LLMTurnResponse(
        spoken_response=speech or "Could you please repeat that?",
        active_language=active_lang,  # type: ignore[arg-type]
        state_updates=updates,
        special_intent=special_intent,  # type: ignore[arg-type]
        should_end_call=bool(parsed_state.get("should_end_call", False)),
        end_reason=parsed_state.get("end_reason"),
    )


async def stream_turn_sentences(
    prompt: str,
    api_key: Optional[str] = None,
    model_name: Optional[str] = None,
) -> AsyncGenerator[tuple[str, object], None]:
    """Stream Gemini output and yield ('sentence', text) in real time, then ('final', (LLMTurnResponse, model))."""
    client = _build_client(api_key)
    models_to_try = _resolve_models(model_name)

    last_exc: Exception | None = None
    for candidate in models_to_try:
        for use_low_thinking in (True, False):
            queue: asyncio.Queue[tuple[str, object]] = asyncio.Queue()
            loop = asyncio.get_running_loop()

            def _worker(model_id: str = candidate, low_think: bool = use_low_thinking) -> None:
                try:
                    cfg = _make_config(low_think)
                    for ch in client.models.generate_content_stream(model=model_id, contents=prompt, config=cfg):
                        tok = getattr(ch, "text", None)
                        if tok:
                            loop.call_soon_threadsafe(queue.put_nowait, ("tok", tok))
                    loop.call_soon_threadsafe(queue.put_nowait, ("eof", model_id))
                except Exception as exc:  # noqa: BLE001
                    loop.call_soon_threadsafe(queue.put_nowait, ("err", exc))

            task = asyncio.create_task(asyncio.to_thread(_worker))
            full_chunks: list[str] = []
            speech_buf = ""
            speech_started = False
            speech_done = False
            failed_exc: Exception | None = None
            used_model = candidate

            while True:
                kind, payload = await queue.get()
                if kind == "err":
                    failed_exc = payload  # type: ignore[assignment]
                    break
                if kind == "eof":
                    used_model = str(payload)
                    break

                tok = str(payload)
                full_chunks.append(tok)
                if speech_done:
                    continue

                speech_buf += tok
                if not speech_started:
                    m = re.search(r"SPEECH:\s*", speech_buf, flags=re.IGNORECASE)
                    if m:
                        speech_started = True
                        speech_buf = speech_buf[m.end() :]
                    elif len(speech_buf) > 16 and not speech_buf.lstrip().startswith(("S", "SP", "SPE", "SPEE", "SPEEC", "SPEECH")):
                        # Model omitted 'SPEECH:' prefix; treat buffer as speech directly.
                        speech_started = True
                    else:
                        continue

                # Check if STATE: marker has arrived inside speech_buf
                state_marker = re.search(r"(?:^|\n)STATE:", speech_buf, flags=re.IGNORECASE)
                if state_marker:
                    tail = speech_buf[: state_marker.start()].strip()
                    while True:
                        sent, tail = pop_complete_sentence(tail)
                        if sent is None:
                            break
                        yield ("sentence", sent)
                    if tail:
                        yield ("sentence", tail)
                    speech_done = True
                    speech_buf = ""
                    continue

                # Emit complete sentences immediately as they arrive
                while True:
                    sent, speech_buf = pop_complete_sentence(speech_buf)
                    if sent is None:
                        break
                    yield ("sentence", sent)

            await task
            if failed_exc is not None:
                last_exc = failed_exc
                if "400" in str(failed_exc) and use_low_thinking:
                    continue  # retry same model without thinking_level
                if _is_retryable_error(failed_exc):
                    break  # move to next fallback model
                raise failed_exc

            full_text = "".join(full_chunks)
            parsed = parse_speech_and_state(full_text)
            if not speech_done and speech_buf.strip():
                rem = re.sub(r"\n?STATE:.*$", "", speech_buf, flags=re.IGNORECASE | re.DOTALL).strip()
                if rem:
                    yield ("sentence", rem)

            yield ("final", (parsed, used_model))
            return

    raise RuntimeError(f"Gemini API failed across models {models_to_try}: {last_exc}")


async def generate_structured_turn(
    prompt: str,
    api_key: Optional[str] = None,
    model_name: Optional[str] = None,
) -> tuple[LLMTurnResponse, str]:
    """Collect streamed turn into a single (LLMTurnResponse, model_used) for REST & eval scripts."""
    async for kind, payload in stream_turn_sentences(prompt, api_key=api_key, model_name=model_name):
        if kind == "final":
            return payload  # type: ignore[return-value]
    raise RuntimeError("Gemini stream ended without final response.")

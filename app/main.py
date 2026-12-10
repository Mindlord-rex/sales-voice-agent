"""FastAPI backend with real-time WebSocket streaming and pipelined TTS."""

from __future__ import annotations

import asyncio
import base64
import os
import re
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.call_manager import CALLS_DIR, CallManager
from app.llm_service import (
    DEFAULT_MODEL,
    LLMConfigurationError,
    generate_structured_turn,
    stream_turn_sentences,
)
from app.models import CallContextConfig
from app.prompt_renderer import load_rag_data, render_turn_prompt
from app.stt_service import transcribe_wav
from app.tts_service import synthesize_speech_mp3

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Aangan Capital LAP Voice Agent", version="1.1.0")
call_manager = CallManager()


class StartCallRequest(BaseModel):
    config: CallContextConfig
    model_name: Optional[str] = None


class TurnRequest(BaseModel):
    customer_utterance: str
    raw_stt_text: Optional[str] = None
    model_name: Optional[str] = None


def _detect_sentence_lang(text: str, fallback_lang: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "Hindi"
    return fallback_lang if fallback_lang in {"English", "Hindi", "Hinglish"} else "English"


async def _run_agent_turn(
    call_id: str,
    customer_utterance: str,
    raw_stt_text: Optional[str],
    api_key: Optional[str],
    model_name: Optional[str],
    record_customer_turn: bool = True,
) -> dict:
    session = call_manager.get_session(call_id)
    if session.state_machine.state.disposition != "IN_PROGRESS":
        raise HTTPException(status_code=400, detail="Call has already ended.")

    if record_customer_turn:
        session.add_turn(
            speaker="customer",
            text=customer_utterance,
            raw_stt_text=raw_stt_text,
        )

    prompt, rendered_vars = render_turn_prompt(
        config=session.config,
        turns=session.turns[:-1] if record_customer_turn else session.turns,
        customer_utterance=customer_utterance,
        state=session.state_machine.state,
    )
    session.last_variables = rendered_vars

    try:
        llm_output, used_model = await generate_structured_turn(
            prompt=prompt,
            api_key=api_key,
            model_name=model_name,
        )
    except LLMConfigurationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"LLM error: {exc}") from exc

    session.model_used = used_model
    adjusted_output, state_diff = session.state_machine.apply_turn(llm_output)

    session.add_turn(
        speaker="agent",
        text=adjusted_output.spoken_response,
        language=adjusted_output.active_language,
        state_diff=state_diff,
        special_intent=adjusted_output.special_intent,
    )

    audio_b64: Optional[str] = None
    tts_voice: Optional[str] = None
    tts_fallback = False
    try:
        mp3_bytes, tts_voice = await synthesize_speech_mp3(
            text=adjusted_output.spoken_response,
            agent_gender=session.config.agent_gender,
            language=adjusted_output.active_language,
        )
        audio_b64 = base64.b64encode(mp3_bytes).decode("ascii")
    except Exception:  # noqa: BLE001
        tts_fallback = True

    session.export_artifacts()

    return {
        "call_id": session.call_id,
        "agent_response": adjusted_output.model_dump(),
        "state": session.state_machine.state.model_dump(),
        "variables": session.last_variables,
        "turns": [t.model_dump() for t in session.turns],
        "audio_b64": audio_b64,
        "tts_voice": tts_voice,
        "tts_fallback": tts_fallback,
        "model_used": used_model,
    }


@app.get("/api/config/defaults")
async def get_defaults() -> dict:
    rag = load_rag_data()
    env_key = os.getenv("GEMINI_API_KEY", "").strip()
    has_env_key = bool(env_key and env_key != "your_google_ai_studio_api_key_here")
    configured = os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    if configured in {"gemini-2.5-flash", "gemini-2.5-flash-lite"}:
        configured = DEFAULT_MODEL
    return {
        "has_env_api_key": has_env_key,
        "default_model": configured,
        "sample_profiles": rag.get("sample_customer_profiles", []),
        "company_overview": rag.get("company_overview", {}),
    }


@app.post("/api/calls/create")
async def create_call(req: StartCallRequest) -> dict:
    session = call_manager.create_session(req.config)
    return {
        "call_id": session.call_id,
        "state": session.state_machine.state.model_dump(),
    }


@app.post("/api/calls/start")
async def start_call(
    req: StartCallRequest,
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> dict:
    session = call_manager.create_session(req.config)
    return await _run_agent_turn(
        call_id=session.call_id,
        customer_utterance="[CALL_CONNECTED_GREET_CUSTOMER]",
        raw_stt_text=None,
        api_key=x_gemini_api_key,
        model_name=req.model_name,
        record_customer_turn=False,
    )


@app.post("/api/calls/{call_id}/turn")
async def post_turn(
    call_id: str,
    req: TurnRequest,
    x_gemini_api_key: Optional[str] = Header(default=None),
) -> dict:
    try:
        call_manager.get_session(call_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    utterance = req.customer_utterance.strip() or "[SILENCE]"
    return await _run_agent_turn(
        call_id=call_id,
        customer_utterance=utterance,
        raw_stt_text=req.raw_stt_text,
        api_key=x_gemini_api_key,
        model_name=req.model_name,
        record_customer_turn=True,
    )


@app.websocket("/ws/calls/{call_id}")
async def call_websocket(websocket: WebSocket, call_id: str):
    """Real-time streaming turn handler: streams sentences + concurrent TTS chunks as they generate."""
    await websocket.accept()
    try:
        session = call_manager.get_session(call_id)
    except KeyError:
        await websocket.send_json({"type": "error", "detail": f"Unknown call_id: {call_id}"})
        await websocket.close()
        return

    try:
        while True:
            msg = await websocket.receive_json()
            if msg.get("type") != "turn":
                continue

            if session.state_machine.state.disposition != "IN_PROGRESS":
                await websocket.send_json({"type": "error", "detail": "Call has already ended."})
                continue

            utterance = (msg.get("customer_utterance") or "").strip() or "[SILENCE]"
            raw_stt = msg.get("raw_stt_text")
            api_key = msg.get("api_key")
            model_name = msg.get("model_name")
            tts_mode = msg.get("tts_mode", "neural")
            record_customer = bool(msg.get("record_customer_turn", True))

            if record_customer:
                session.add_turn(speaker="customer", text=utterance, raw_stt_text=raw_stt)

            prompt, rendered_vars = render_turn_prompt(
                config=session.config,
                turns=session.turns[:-1] if record_customer else session.turns,
                customer_utterance=utterance,
                state=session.state_machine.state,
            )
            session.last_variables = rendered_vars

            tts_queue: asyncio.Queue[tuple[int, str, str, asyncio.Task | None] | None] = asyncio.Queue()

            async def _tts_sender():
                while True:
                    item = await tts_queue.get()
                    if item is None:
                        break
                    idx, sent_text, sent_lang, task = item
                    if task is None:
                        await websocket.send_json(
                            {"type": "speech_chunk", "index": idx, "text": sent_text, "language": sent_lang}
                        )
                        continue
                    try:
                        mp3_bytes, voice = await task
                        await websocket.send_json(
                            {
                                "type": "audio_chunk",
                                "index": idx,
                                "text": sent_text,
                                "language": sent_lang,
                                "tts_voice": voice,
                                "audio_b64": base64.b64encode(mp3_bytes).decode("ascii"),
                            }
                        )
                    except Exception:  # noqa: BLE001
                        await websocket.send_json(
                            {"type": "speech_chunk", "index": idx, "text": sent_text, "language": sent_lang}
                        )

            sender_task = asyncio.create_task(_tts_sender())
            sent_idx = 0
            llm_output = None
            used_model = model_name or DEFAULT_MODEL

            try:
                async for kind, payload in stream_turn_sentences(
                    prompt=prompt,
                    api_key=api_key,
                    model_name=model_name,
                ):
                    if kind == "sentence":
                        sent_text = str(payload)
                        sent_lang = _detect_sentence_lang(
                            sent_text, session.state_machine.state.active_language
                        )
                        tts_task = (
                            asyncio.create_task(
                                synthesize_speech_mp3(
                                    text=sent_text,
                                    agent_gender=session.config.agent_gender,
                                    language=sent_lang,
                                )
                            )
                            if tts_mode == "neural"
                            else None
                        )
                        await tts_queue.put((sent_idx, sent_text, sent_lang, tts_task))
                        sent_idx += 1
                    elif kind == "final":
                        llm_output, used_model = payload  # type: ignore[misc]
            except Exception as exc:  # noqa: BLE001
                await tts_queue.put(None)
                await sender_task
                await websocket.send_json({"type": "error", "detail": str(exc)})
                continue

            await tts_queue.put(None)
            await sender_task

            if llm_output is not None:
                session.model_used = used_model
                adjusted_output, state_diff = session.state_machine.apply_turn(llm_output)
                session.add_turn(
                    speaker="agent",
                    text=adjusted_output.spoken_response,
                    language=adjusted_output.active_language,
                    state_diff=state_diff,
                    special_intent=adjusted_output.special_intent,
                )
                session.export_artifacts()
                await websocket.send_json(
                    {
                        "type": "turn_complete",
                        "call_id": session.call_id,
                        "agent_response": adjusted_output.model_dump(),
                        "state": session.state_machine.state.model_dump(),
                        "variables": session.last_variables,
                        "turns": [t.model_dump() for t in session.turns],
                        "model_used": used_model,
                    }
                )
    except WebSocketDisconnect:
        return


@app.post("/api/stt/transcribe")
async def stt_transcribe(
    audio: UploadFile = File(...),
    language_hint: Optional[str] = Form(default=None),
) -> dict:
    wav_bytes = await audio.read()
    if len(wav_bytes) < 44:
        raise HTTPException(status_code=400, detail="Audio clip too short.")
    try:
        text = await transcribe_wav(wav_bytes, language_hint=language_hint)
        return {"text": text}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"STT error: {exc}") from exc


@app.post("/api/calls/{call_id}/recording")
async def upload_recording(call_id: str, recording: UploadFile = File(...)) -> dict:
    data = await recording.read()
    if len(data) < 44 or data[:4] != b"RIFF":
        raise HTTPException(status_code=400, detail="Invalid WAV recording payload.")

    call_dir = CALLS_DIR / call_id
    call_dir.mkdir(parents=True, exist_ok=True)
    rec_path = call_dir / "recording.wav"
    rec_path.write_bytes(data)

    try:
        session = call_manager.get_session(call_id)
        session.has_recording = True
        session.export_artifacts()
    except KeyError:
        pass

    return {"status": "saved", "bytes": len(data), "recording_url": f"/api/calls/{call_id}/recording"}


@app.get("/api/calls")
async def list_calls() -> dict:
    return {"calls": call_manager.list_saved_calls()}


@app.get("/api/calls/{call_id}")
async def get_call_details(call_id: str) -> dict:
    call_dir = CALLS_DIR / call_id
    log_path = call_dir / "call_log.json"
    md_path = call_dir / "transcript.md"
    if not log_path.is_file():
        raise HTTPException(status_code=404, detail="Call log not found.")
    return {
        "call_log": log_path.read_text(encoding="utf-8"),
        "transcript_md": md_path.read_text(encoding="utf-8") if md_path.is_file() else "",
    }


@app.get("/api/calls/{call_id}/recording")
async def get_recording(call_id: str):
    rec_path = CALLS_DIR / call_id / "recording.wav"
    if not rec_path.is_file():
        raise HTTPException(status_code=404, detail="Recording not found.")
    return FileResponse(rec_path, media_type="audio/wav", filename=f"{call_id}_recording.wav")


@app.get("/api/calls/{call_id}/transcript")
async def get_transcript(call_id: str):
    md_path = CALLS_DIR / call_id / "transcript.md"
    if not md_path.is_file():
        raise HTTPException(status_code=404, detail="Transcript not found.")
    return FileResponse(md_path, media_type="text/markdown", filename=f"{call_id}_transcript.md")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")

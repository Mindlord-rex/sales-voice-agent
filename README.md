# Aangan Capital — Outbound LAP Voice Agent

An AI-powered outbound voice agent built on a **₹0 stack** for **Aangan Capital's Loan Against Property (LAP)** preliminary qualification workflow.

## Architecture (₹0 Budget)

- **LLM:** Google AI Studio Free Tier (`google-genai`, configurable Flash model with 429 retry & Flash-Lite fallback) outputting structured JSON + spoken responses.
- **Prompt Template:** [prompts/system_prompt.md](prompts/system_prompt.md) implementing all 11 required context variables (`company_name`, `customer_name`, `agent_name`, `agent_gender`, `current_date`, `current_day`, `current_time`, `additional_context_from_rag`, `language_to_speak`, `conversation_history`, `customer_utterance`).
- **Deterministic State Machine:** [app/state_machine.py](app/state_machine.py) tracks the 7 required eligibility fields across out-of-order and revised answers while strictly enforcing immediate disqualifications, loan-transfer handoffs, >₹75 lakh negotiation, and the 7-field qualification gate.
- **TTS:** `edge-tts` (`en-IN-NeerjaNeural`, `en-IN-PrabhatNeural`, `hi-IN-SwaraNeural`, `hi-IN-MadhurNeural`) matched dynamically to `agent_gender` and active language, with browser `speechSynthesis` fallback.
- **STT:** Dual selectable modes—Browser **Web Speech API** (`en-IN` / `hi-IN`) or local **`faster-whisper`** (`int8` CPU, raw 16kHz WAV, no system FFmpeg needed), plus a noisy-transcript review toggle.
- **Call Recording & Exports:** Web Audio mixes microphone + agent TTS audio into a single downloadable `.wav` per call alongside `transcript.md` and `call_log.json` under `artifacts/calls/<call_id>/`.

## Setup & Running Locally

1. Copy `.env.example` to `.env` and add your free Google AI Studio key (`GEMINI_API_KEY`):
   ```powershell
   copy .env.example .env
   ```
   *(Or leave `.env` unedited and paste your key directly in the browser UI's `Gemini API Key` field.)*

2. Start the FastAPI server:
   ```powershell
   .venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
   ```

3. Open `http://localhost:8000` in Chrome or Edge, allow microphone access, pick a sample customer profile, and click **Start Outbound Call**.

## Running Tests

### 1. Automated Unit & API Integration Tests (Offline / Mocked)
```powershell
.venv\Scripts\python.exe -m pytest -v
```

### 2. Live 8-Scenario Evaluation Script (Requires `GEMINI_API_KEY`)
```powershell
.venv\Scripts\python.exe scripts\run_scenario_eval.py
```

## Free-Tier Limitations & Trade-Offs
- **No Real PSTN Telephony:** Simulated via browser microphone/speakers instead of paid cellular dialers.
- **Gemini Free Tier Quotas & Data Terms:** Subject to Google AI Studio RPM/TPM caps and free-tier data review policies; strictly use fictional customer details.
- **`edge-tts` Internet Dependency:** Uses Microsoft Edge's online neural Read Aloud endpoint; falls back to browser `speechSynthesis` if unreachable.
- **Recording Format:** Exports uncompressed 16kHz mono `.wav` (~1.9 MB/min) to avoid requiring system `ffmpeg`.

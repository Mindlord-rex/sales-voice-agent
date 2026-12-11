"""End-to-end FastAPI endpoint tests with mocked Gemini/TTS services."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.llm_service import parse_speech_and_state
from app.main import app
from app.models import EligibilityUpdate, LLMTurnResponse
from app.tts_service import pop_complete_sentence

client = TestClient(app)


def test_sentence_splitter_respects_decimals():
    sent, rest = pop_complete_sentence("Your offer is ₹75.5 lakh maximum. Would you like to proceed?")
    assert sent == "Your offer is ₹75.5 lakh maximum."
    assert rest == "Would you like to proceed?"


def test_parse_speech_and_state_handles_streaming_format():
    raw = (
        "SPEECH: Ji bilkul Vikram ji, main samajh gaya. Aapki property residential hai.\n"
        'STATE: {"active_language":"Hindi","state_updates":{"identity_verified":true,"property_type":"residential"},"special_intent":"none","should_end_call":false}'
    )
    parsed = parse_speech_and_state(raw)
    assert "Vikram ji" in parsed.spoken_response
    assert parsed.active_language == "Hindi"
    assert parsed.state_updates.identity_verified is True
    assert parsed.state_updates.property_type == "residential"


def test_defaults_and_ui_served():
    res = client.get("/")
    assert res.status_code == 200
    assert "Aangan Capital" in res.text

    cfg = client.get("/api/config/defaults")
    assert cfg.status_code == 200
    data = cfg.json()
    assert len(data["sample_profiles"]) >= 3


def test_full_call_lifecycle_and_exports(tmp_path: Path):
    turns_iter = iter(
        [
            (
                LLMTurnResponse(
                    spoken_response="Good afternoon! Am I speaking with Rahul Sharma?",
                    active_language="English",
                    state_updates=EligibilityUpdate(),
                ),
                "gemini-mock",
            ),
            (
                LLMTurnResponse(
                    spoken_response="Thank you Rahul. You have a pre-approved LAP offer up to 75 lakh. What type of property do you own?",
                    active_language="English",
                    state_updates=EligibilityUpdate(
                        identity_verified=True,
                        property_type="residential",
                        ownership_status="sole",
                    ),
                ),
                "gemini-mock",
            ),
            (
                LLMTurnResponse(
                    spoken_response="Got it. Our senior loan expert will call you shortly with exact rates.",
                    active_language="English",
                    state_updates=EligibilityUpdate(
                        original_documents_available=True,
                        requested_loan_amount_lakhs=50,
                        occupation="salaried",
                        income_mode="bank",
                        property_market_value_lakhs=110,
                        tenure_years=10,
                    ),
                    special_intent="qualified_complete",
                    should_end_call=True,
                ),
                "gemini-mock",
            ),
        ]
    )

    async def fake_llm(*args, **kwargs):
        return next(turns_iter)

    with (
        patch("app.main.generate_structured_turn", side_effect=fake_llm),
        patch("app.main.synthesize_speech_mp3", new=AsyncMock(return_value=(b"FAKE_MP3", "en-IN-NeerjaNeural"))),
        patch("app.call_manager.CALLS_DIR", tmp_path),
        patch("app.main.CALLS_DIR", tmp_path),
    ):
        start = client.post(
            "/api/calls/start",
            json={"config": {"customer_name": "Rahul Sharma", "agent_name": "Ananya", "agent_gender": "female"}},
        )
        assert start.status_code == 200
        start_data = start.json()
        call_id = start_data["call_id"]
        assert start_data["audio_b64"] is not None
        assert len(start_data["variables"]) == 11
        expected_keys = {
            "company_name",
            "customer_name",
            "agent_name",
            "agent_gender",
            "current_date",
            "current_day",
            "current_time",
            "additional_context_from_rag",
            "language_to_speak",
            "conversation_history",
            "customer_utterance",
        }
        assert set(start_data["variables"].keys()) == expected_keys

        t1 = client.post(f"/api/calls/{call_id}/turn", json={"customer_utterance": "Yes speaking, it is my own flat."})
        assert t1.status_code == 200
        assert t1.json()["state"]["disposition"] == "IN_PROGRESS"

        t2 = client.post(
            f"/api/calls/{call_id}/turn",
            json={"customer_utterance": "Yes original papers are with me, need 50 lakh for 10 years, salaried bank credit, value 1.1 crore."},
        )
        assert t2.status_code == 200
        assert t2.json()["state"]["disposition"] == "QUALIFIED"

        fake_wav = b"RIFF" + b"\x00" * 44
        rec = client.post(
            f"/api/calls/{call_id}/recording",
            files={"recording": ("call.wav", fake_wav, "audio/wav")},
        )
        assert rec.status_code == 200

        got_rec = client.get(f"/api/calls/{call_id}/recording")
        assert got_rec.status_code == 200
        got_md = client.get(f"/api/calls/{call_id}/transcript")
        assert got_md.status_code == 200
        assert "QUALIFIED" in got_md.text

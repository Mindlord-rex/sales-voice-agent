"""In-memory call session registry and artifact exporter (transcripts, logs, WAV recordings)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from app.models import CallContextConfig, TranscriptTurn
from app.state_machine import EligibilityStateMachine

BASE_DIR = Path(__file__).resolve().parent.parent
CALLS_DIR = BASE_DIR / "artifacts" / "calls"
IST = timezone(timedelta(hours=5, minutes=30), name="IST")


@dataclass
class CallSession:
    call_id: str
    config: CallContextConfig
    state_machine: EligibilityStateMachine
    created_at_iso: str
    turns: list[TranscriptTurn] = field(default_factory=list)
    last_variables: dict[str, str] = field(default_factory=dict)
    model_used: Optional[str] = None
    has_recording: bool = False

    def add_turn(
        self,
        speaker: str,
        text: str,
        raw_stt_text: Optional[str] = None,
        language: Optional[str] = None,
        state_diff: Optional[dict[str, Any]] = None,
        special_intent: Optional[str] = None,
    ) -> TranscriptTurn:
        turn = TranscriptTurn(
            turn_index=len(self.turns) + 1,
            timestamp_iso=datetime.now(IST).isoformat(timespec="seconds"),
            speaker=speaker,  # type: ignore[arg-type]
            text=text,
            raw_stt_text=raw_stt_text,
            language=language,  # type: ignore[arg-type]
            state_diff=state_diff or {},
            special_intent=special_intent,
        )
        self.turns.append(turn)
        return turn

    @property
    def call_dir(self) -> Path:
        return CALLS_DIR / self.call_id

    def export_artifacts(self) -> dict[str, str]:
        """Write call_log.json and transcript.md to artifacts/calls/<call_id>/."""
        self.call_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.call_dir / "call_log.json"
        md_path = self.call_dir / "transcript.md"

        payload = {
            "call_id": self.call_id,
            "created_at": self.created_at_iso,
            "model_used": self.model_used,
            "context_config": self.config.model_dump(),
            "last_rendered_variables": self.last_variables,
            "final_state": self.state_machine.state.model_dump(),
            "turns": [t.model_dump() for t in self.turns],
            "has_recording": self.has_recording,
        }
        log_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

        state = self.state_machine.state
        e = state.eligibility
        md_lines = [
            f"# Call Transcript — {self.call_id}",
            "",
            f"- **Date/Time:** {self.created_at_iso}",
            f"- **Customer:** {self.config.customer_name}",
            f"- **Agent:** {self.config.agent_name} ({self.config.agent_gender})",
            f"- **Configured Language:** {self.config.language_to_speak}",
            f"- **Final Disposition:** `{state.disposition}`",
            f"- **Model Used:** `{self.model_used or 'N/A'}`",
        ]
        if state.disqualification_reason:
            md_lines.append(f"- **Disqualification Reason:** {state.disqualification_reason}")
        if state.callback_time:
            md_lines.append(f"- **Callback Time:** {state.callback_time}")

        md_lines.extend(
            [
                "",
                "## Collected Eligibility Data",
                f"- **Property Type:** {e.property_type}",
                f"- **Ownership Status:** {e.ownership_status}",
                f"- **Original Documents Available:** {e.original_documents_available}",
                f"- **Requested Loan Amount (Lakhs):** {e.requested_loan_amount_lakhs}",
                f"- **Occupation:** {e.occupation}",
                f"- **Income Mode:** {e.income_mode}",
                f"- **Market Value (Lakhs):** {e.property_market_value_lakhs}",
                f"- **Tenure (Years):** {e.tenure_years}",
                "",
                "## Conversation Transcript",
            ]
        )

        for t in self.turns:
            speaker_label = "Agent" if t.speaker == "agent" else "Customer"
            md_lines.append(f"**[{t.turn_index}] {speaker_label}** ({t.timestamp_iso}): {t.text}")
            if t.raw_stt_text and t.raw_stt_text != t.text:
                md_lines.append(f"  - *Raw STT:* `{t.raw_stt_text}`")
            if t.state_diff:
                md_lines.append(f"  - *State Diff:* `{json.dumps(t.state_diff, ensure_ascii=False)}`")

        md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        return {"log_path": str(log_path), "transcript_path": str(md_path)}


class CallManager:
    """Stores active and completed call sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, CallSession] = {}

    def create_session(self, config: CallContextConfig) -> CallSession:
        ts = datetime.now(IST)
        call_id = f"call_{ts.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        session = CallSession(
            call_id=call_id,
            config=config,
            state_machine=EligibilityStateMachine(config.language_to_speak),
            created_at_iso=ts.isoformat(timespec="seconds"),
        )
        self._sessions[call_id] = session
        return session

    def get_session(self, call_id: str) -> CallSession:
        if call_id not in self._sessions:
            raise KeyError(f"Unknown call_id: {call_id}")
        return self._sessions[call_id]

    def list_saved_calls(self) -> list[dict[str, Any]]:
        if not CALLS_DIR.exists():
            return []
        items = []
        for entry in sorted(CALLS_DIR.iterdir(), reverse=True):
            log_file = entry / "call_log.json"
            if log_file.is_file():
                try:
                    data = json.loads(log_file.read_text(encoding="utf-8"))
                    items.append(
                        {
                            "call_id": data.get("call_id", entry.name),
                            "created_at": data.get("created_at"),
                            "customer_name": data.get("context_config", {}).get("customer_name"),
                            "language": data.get("context_config", {}).get("language_to_speak"),
                            "disposition": data.get("final_state", {}).get("disposition"),
                            "has_recording": (entry / "recording.wav").is_file(),
                        }
                    )
                except Exception:  # noqa: BLE001
                    continue
        return items

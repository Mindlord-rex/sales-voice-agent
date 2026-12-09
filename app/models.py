"""Pydantic schemas for call context, LLM structured outputs, and eligibility state."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


PropertyType = Literal["residential", "commercial", "industrial", "agricultural"]
OwnershipStatus = Literal["sole", "joint"]
OccupationType = Literal["salaried", "self_employed", "other"]
IncomeMode = Literal["bank", "cash", "mixed"]
AgentGender = Literal["female", "male"]
LanguageCode = Literal["English", "Hindi", "Hinglish"]
SpecialIntent = Literal[
    "none",
    "busy_callback",
    "loan_transfer",
    "over_75L_negotiation",
    "wrong_person",
    "refusal_or_opt_out",
    "human_request",
    "disqualified",
    "qualified_complete",
]
CallDisposition = Literal[
    "IN_PROGRESS",
    "QUALIFIED",
    "DISQUALIFIED",
    "LOAN_TRANSFER",
    "CALLBACK_SCHEDULED",
    "WRONG_PERSON",
    "OPTED_OUT",
]


class CallContextConfig(BaseModel):
    """The context parameters configuring an outbound call session."""

    company_name: str = "Aangan Capital"
    customer_name: str = "Rahul Sharma"
    agent_name: str = "Ananya"
    agent_gender: AgentGender = "female"
    language_to_speak: LanguageCode = "English"
    additional_context_from_rag: str = ""
    current_date: Optional[str] = None
    current_day: Optional[str] = None
    current_time: Optional[str] = None


class EligibilityData(BaseModel):
    """The seven eligibility data points collected during the LAP call."""

    property_type: Optional[PropertyType] = None
    ownership_status: Optional[OwnershipStatus] = None
    original_documents_available: Optional[bool] = None
    requested_loan_amount_lakhs: Optional[float] = None
    occupation: Optional[OccupationType] = None
    income_mode: Optional[IncomeMode] = None
    property_market_value_lakhs: Optional[float] = None
    tenure_years: Optional[float] = None


class EligibilityUpdate(BaseModel):
    """Partial updates extracted from a single customer turn."""

    property_type: Optional[PropertyType] = None
    ownership_status: Optional[OwnershipStatus] = None
    original_documents_available: Optional[bool] = None
    requested_loan_amount_lakhs: Optional[float] = None
    occupation: Optional[OccupationType] = None
    income_mode: Optional[IncomeMode] = None
    property_market_value_lakhs: Optional[float] = None
    tenure_years: Optional[float] = None

    identity_verified: Optional[bool] = None
    wrong_person_unavailable: Optional[bool] = None
    callback_requested: Optional[bool] = None
    callback_time: Optional[str] = None
    existing_loan_detected: Optional[bool] = None
    over_75L_decision: Optional[Literal["accepted_75L", "declined"]] = None
    customer_declined_offer: Optional[bool] = None
    human_handoff_requested: Optional[bool] = None


class LLMTurnResponse(BaseModel):
    """Structured response produced by Gemini on every conversation turn."""

    spoken_response: str = Field(
        ...,
        description="Natural spoken response in 1-3 short sentences with no markdown or bullet points.",
    )
    active_language: LanguageCode = Field(
        default="English",
        description="Language of spoken_response (English, Hindi, or Hinglish) for TTS voice selection.",
    )
    state_updates: EligibilityUpdate = Field(default_factory=EligibilityUpdate)
    special_intent: SpecialIntent = "none"
    should_end_call: bool = False
    end_reason: Optional[str] = None


class CallState(BaseModel):
    """Authoritative deterministic state for an active or completed call."""

    eligibility: EligibilityData = Field(default_factory=EligibilityData)
    identity_verified: bool = False
    wrong_person_unavailable: bool = False
    callback_requested: bool = False
    callback_time: Optional[str] = None
    existing_loan_detected: bool = False
    over_75L_offered: bool = False
    over_75L_decision: Optional[Literal["accepted_75L", "declined"]] = None
    customer_declined_offer: bool = False
    human_handoff_requested: bool = False
    disposition: CallDisposition = "IN_PROGRESS"
    disqualification_reason: Optional[str] = None
    missing_fields: list[str] = Field(default_factory=list)
    active_language: LanguageCode = "English"
    should_end_call: bool = False


class TranscriptTurn(BaseModel):
    """A single turn recorded for auditability and testing deliverables."""

    turn_index: int
    timestamp_iso: str
    speaker: Literal["agent", "customer"]
    text: str
    raw_stt_text: Optional[str] = None
    language: Optional[LanguageCode] = None
    state_diff: dict = Field(default_factory=dict)
    special_intent: Optional[str] = None

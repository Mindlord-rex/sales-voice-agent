"""Prompt template loader and 11-variable renderer with in-memory caching."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from app.models import CallContextConfig, CallState, TranscriptTurn

BASE_DIR = Path(__file__).resolve().parent.parent
PROMPT_PATH = BASE_DIR / "prompts" / "system_prompt.md"
RAG_PATH = BASE_DIR / "data" / "rag_context.json"
IST = timezone(timedelta(hours=5, minutes=30), name="IST")

OUTPUT_FORMAT_INSTRUCTIONS = """
# Output Format (STRICT — for real-time voice streaming)
Respond in EXACTLY two parts on separate lines (no markdown fences, no extra text):
SPEECH: <Your natural 1-3 short spoken sentences, plain text only>
STATE: {"active_language":"English|Hindi|Hinglish","state_updates":{"property_type":null,"ownership_status":null,"original_documents_available":null,"requested_loan_amount_lakhs":null,"occupation":null,"income_mode":null,"property_market_value_lakhs":null,"tenure_years":null,"identity_verified":null,"wrong_person_unavailable":null,"callback_requested":null,"callback_time":null,"existing_loan_detected":null,"over_75L_decision":null,"customer_declined_offer":null,"human_handoff_requested":null},"special_intent":"none|busy_callback|loan_transfer|over_75L_negotiation|wrong_person|refusal_or_opt_out|human_request|disqualified|qualified_complete","should_end_call":false,"end_reason":null}
Only include non-null keys in state_updates when newly learned or revised in this turn.
""".strip()


@lru_cache(maxsize=1)
def load_prompt_template() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def load_rag_data() -> dict:
    return json.loads(RAG_PATH.read_text(encoding="utf-8"))


def build_default_rag_context(extra_context: str = "") -> str:
    """Combine verified Aangan Capital knowledge with any call-specific customer RAG note."""
    rag = load_rag_data()
    overview = rag.get("company_overview", {})
    lines = [
        f"Company: {overview.get('company_name', 'Aangan Capital')}",
        f"Product: {overview.get('product_name', 'Pre-Approved Loan Against Property (LAP)')}",
        f"Max Offer: {overview.get('max_offer_amount', '₹75,00,000')}",
        f"Tenure: {overview.get('tenure_range', '3 to 15 years')}",
        f"Policy: {overview.get('pricing_and_fees_policy', '')}",
        f"Transfer Policy: {overview.get('transfer_policy', '')}",
        f"Privacy: {overview.get('privacy_assurance', '')}",
    ]
    if extra_context.strip():
        lines.append(f"Customer Note: {extra_context.strip()}")
    return "\n".join(lines)


def format_conversation_history(turns: list[TranscriptTurn]) -> str:
    if not turns:
        return "(No prior turns yet — start of call.)"
    return "\n".join(
        f"{'Agent' if t.speaker == 'agent' else 'Customer'}: {t.text}"
        for t in turns
    )


def format_state_guidance(state: CallState) -> str:
    """Summarize deterministic call state so Gemini never forgets collected fields."""
    e = state.eligibility
    collected = []
    if e.property_type is not None:
        collected.append(f"property_type={e.property_type}")
    if e.ownership_status is not None:
        collected.append(f"ownership_status={e.ownership_status}")
    if e.original_documents_available is not None:
        collected.append(f"original_documents_available={e.original_documents_available}")
    if e.requested_loan_amount_lakhs is not None:
        collected.append(f"requested_loan_amount_lakhs={e.requested_loan_amount_lakhs:g}")
    if e.occupation is not None:
        collected.append(f"occupation={e.occupation}")
    if e.income_mode is not None:
        collected.append(f"income_mode={e.income_mode}")
    if e.property_market_value_lakhs is not None:
        collected.append(f"property_market_value_lakhs={e.property_market_value_lakhs:g}")
    if e.tenure_years is not None:
        collected.append(f"tenure_years={e.tenure_years:g}")

    over_75_note = ""
    if (
        e.requested_loan_amount_lakhs is not None
        and e.requested_loan_amount_lakhs > 75.0
        and state.over_75L_decision != "accepted_75L"
    ):
        over_75_note = (
            "\nPENDING >₹75L NEGOTIATION: Confirm whether customer accepts ₹75 lakh max or declines."
        )

    return (
        "\n[AUTHORITATIVE_CALL_STATE]\n"
        f"- identity_verified: {state.identity_verified}\n"
        f"- collected_fields: {', '.join(collected) if collected else 'none yet'}\n"
        f"- missing_fields: {', '.join(state.missing_fields) if state.missing_fields else 'NONE (all 7 collected)'}"
        f"{over_75_note}"
    )


def render_turn_prompt(
    config: CallContextConfig,
    turns: list[TranscriptTurn],
    customer_utterance: str,
    state: CallState,
) -> tuple[str, dict[str, str]]:
    """Render the full prompt with all 11 required variables and return (prompt_text, variables_dict)."""
    now = datetime.now(IST)
    current_date = config.current_date or now.strftime("%Y-%m-%d")
    current_day = config.current_day or now.strftime("%A")
    current_time = config.current_time or now.strftime("%I:%M %p IST")

    rag_block = build_default_rag_context(config.additional_context_from_rag) + "\n" + format_state_guidance(state)
    history_text = format_conversation_history(turns)

    variables = {
        "company_name": config.company_name,
        "customer_name": config.customer_name,
        "agent_name": config.agent_name,
        "agent_gender": config.agent_gender,
        "current_date": current_date,
        "current_day": current_day,
        "current_time": current_time,
        "additional_context_from_rag": rag_block,
        "language_to_speak": config.language_to_speak,
        "conversation_history": history_text,
        "customer_utterance": customer_utterance,
    }

    prompt = load_prompt_template()
    for key, val in variables.items():
        prompt = prompt.replace(f"{{{{{key}}}}}", val)

    return prompt + "\n\n" + OUTPUT_FORMAT_INSTRUCTIONS, variables

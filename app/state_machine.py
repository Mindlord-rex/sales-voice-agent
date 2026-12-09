"""Deterministic eligibility validation and conversation state machine."""

from __future__ import annotations

from typing import Any
from app.models import CallState, EligibilityData, LLMTurnResponse

MAX_LOAN_AMOUNT_LAKHS = 75.0
MIN_TENURE_YEARS = 3.0
MAX_TENURE_YEARS = 15.0
ELIGIBLE_PROPERTY_TYPES = {"residential", "commercial", "industrial"}
ELIGIBLE_OWNERSHIP = {"sole", "joint"}
ELIGIBLE_OCCUPATIONS = {"salaried", "self_employed"}


def compute_missing_fields(data: EligibilityData, over_75l_pending: bool = False) -> list[str]:
    """Return human-readable names of any of the 7 required eligibility fields still missing."""
    missing: list[str] = []
    if data.property_type is None:
        missing.append("property_type (residential/commercial/industrial)")
    if data.ownership_status is None:
        missing.append("ownership_status (sole/joint)")
    if data.original_documents_available is None:
        missing.append("original_documents_available (yes/no)")
    if data.requested_loan_amount_lakhs is None or over_75l_pending:
        missing.append("requested_loan_amount_lakhs (<= ₹75 lakh)")
    if data.occupation is None or data.income_mode is None:
        missing.append("occupation_and_income_mode (salaried/self-employed + bank mode)")
    if data.property_market_value_lakhs is None:
        missing.append("property_market_value_lakhs")
    if data.tenure_years is None:
        missing.append("tenure_years (3-15 years)")
    return missing


def check_disqualification(state: CallState) -> str | None:
    """Return a clear reason string if any eligibility rule is violated, else None."""
    e = state.eligibility

    if e.property_type == "agricultural":
        return "Agricultural property is not eligible for this Loan Against Property offer."
    if e.property_type is not None and e.property_type not in ELIGIBLE_PROPERTY_TYPES:
        return f"Property type '{e.property_type}' is not eligible."

    if e.original_documents_available is False:
        return "Original property documents must be available for verification."

    if e.income_mode == "cash":
        return "Cash-only income is not eligible; income must be received through a bank."
    if e.occupation == "other" and e.income_mode != "bank":
        return "Only salaried or self-employed applicants with bank-credited income are eligible."

    if e.tenure_years is not None and (
        e.tenure_years < MIN_TENURE_YEARS or e.tenure_years > MAX_TENURE_YEARS
    ):
        return (
            f"Requested tenure of {e.tenure_years:g} years is outside the permitted "
            f"{int(MIN_TENURE_YEARS)} to {int(MAX_TENURE_YEARS)} year range."
        )

    if state.over_75L_decision == "declined":
        return "Customer declined the maximum ₹75 lakh offer limit."

    if e.requested_loan_amount_lakhs is not None and e.requested_loan_amount_lakhs <= 0:
        return "Requested loan amount must be greater than zero."

    return None


class EligibilityStateMachine:
    """Applies LLM turn extractions to authoritative CallState and enforces business rules."""

    def __init__(self, initial_language: str = "English") -> None:
        lang = initial_language if initial_language in {"English", "Hindi", "Hinglish"} else "English"
        self.state = CallState(
            active_language=lang,  # type: ignore[arg-type]
            missing_fields=compute_missing_fields(EligibilityData()),
        )

    def apply_turn(self, llm_output: LLMTurnResponse) -> tuple[LLMTurnResponse, dict[str, Any]]:
        """Merge extracted updates, enforce deterministic gates, and return (adjusted_output, state_diff)."""
        if self.state.disposition != "IN_PROGRESS":
            # Terminal calls should stay terminal.
            llm_output.should_end_call = True
            return llm_output, {}

        diff: dict[str, Any] = {}
        upd = llm_output.state_updates
        self.state.active_language = llm_output.active_language

        # Merge the 7 eligibility fields (supports out-of-order & answer revisions).
        eligibility_fields = (
            "property_type",
            "ownership_status",
            "original_documents_available",
            "requested_loan_amount_lakhs",
            "occupation",
            "income_mode",
            "property_market_value_lakhs",
            "tenure_years",
        )
        for field in eligibility_fields:
            new_val = getattr(upd, field)
            if new_val is not None:
                old_val = getattr(self.state.eligibility, field)
                if old_val != new_val:
                    setattr(self.state.eligibility, field, new_val)
                    diff[field] = {"old": old_val, "new": new_val}

        # Merge conversation control flags.
        flag_fields = (
            "identity_verified",
            "wrong_person_unavailable",
            "callback_requested",
            "callback_time",
            "existing_loan_detected",
            "over_75L_decision",
            "customer_declined_offer",
            "human_handoff_requested",
        )
        for field in flag_fields:
            new_val = getattr(upd, field)
            if new_val is not None:
                old_val = getattr(self.state, field)
                if old_val != new_val:
                    setattr(self.state, field, new_val)
                    diff[field] = {"old": old_val, "new": new_val}

        # Special-intent triggers act as backup signals for critical terminal conditions.
        if llm_output.special_intent == "loan_transfer" and not self.state.existing_loan_detected:
            self.state.existing_loan_detected = True
            diff["existing_loan_detected"] = {"old": False, "new": True}

        if llm_output.special_intent == "busy_callback" and not self.state.callback_requested:
            self.state.callback_requested = True
            diff["callback_requested"] = {"old": False, "new": True}

        # Handle > ₹75L negotiation resolution.
        amt = self.state.eligibility.requested_loan_amount_lakhs
        if amt is not None and amt > MAX_LOAN_AMOUNT_LAKHS:
            self.state.over_75L_offered = True
            if self.state.over_75L_decision == "accepted_75L":
                self.state.eligibility.requested_loan_amount_lakhs = MAX_LOAN_AMOUNT_LAKHS
                diff["requested_loan_amount_lakhs"] = {"old": amt, "new": MAX_LOAN_AMOUNT_LAKHS}

        over_75l_pending = (
            self.state.eligibility.requested_loan_amount_lakhs is not None
            and self.state.eligibility.requested_loan_amount_lakhs > MAX_LOAN_AMOUNT_LAKHS
            and self.state.over_75L_decision != "accepted_75L"
        )

        self.state.missing_fields = compute_missing_fields(
            self.state.eligibility,
            over_75l_pending=over_75l_pending,
        )

        # Evaluate terminal transitions in strict priority order.
        # 1. Loan transfer always takes highest priority over fresh-loan qualification.
        if self.state.existing_loan_detected:
            self.state.disposition = "LOAN_TRANSFER"
            self.state.should_end_call = True
            llm_output.should_end_call = True
            llm_output.special_intent = "loan_transfer"
            llm_output.end_reason = llm_output.end_reason or "Existing property loan / EMI reduction transfer"
            return llm_output, diff

        # 2. Immediate disqualification check.
        disq_reason = check_disqualification(self.state)
        if disq_reason is not None:
            self.state.disposition = "DISQUALIFIED"
            self.state.disqualification_reason = disq_reason
            self.state.should_end_call = True
            llm_output.should_end_call = True
            llm_output.special_intent = "disqualified"
            llm_output.end_reason = disq_reason
            return llm_output, diff

        # 3. Wrong person unavailable.
        if self.state.wrong_person_unavailable:
            self.state.disposition = "WRONG_PERSON"
            self.state.should_end_call = True
            llm_output.should_end_call = True
            return llm_output, diff

        # 4. Callback scheduled (only end once callback time is captured or LLM explicitly confirmed closing).
        if self.state.callback_requested and (self.state.callback_time or llm_output.should_end_call):
            self.state.disposition = "CALLBACK_SCHEDULED"
            self.state.should_end_call = True
            llm_output.should_end_call = True
            return llm_output, diff

        # 5. Customer opted out / refused offer.
        if self.state.customer_declined_offer:
            self.state.disposition = "OPTED_OUT"
            self.state.should_end_call = True
            llm_output.should_end_call = True
            return llm_output, diff

        # 6. Qualification Gate: ONLY qualify when identity verified + ALL 7 fields valid.
        if (
            self.state.identity_verified
            and not self.state.missing_fields
            and not over_75l_pending
            and self.state.eligibility.income_mode == "bank"
            and self.state.eligibility.occupation in ELIGIBLE_OCCUPATIONS
            and self.state.eligibility.ownership_status in ELIGIBLE_OWNERSHIP
            and self.state.eligibility.property_type in ELIGIBLE_PROPERTY_TYPES
            and self.state.eligibility.original_documents_available is True
        ):
            self.state.disposition = "QUALIFIED"
            self.state.should_end_call = True
            llm_output.should_end_call = True
            llm_output.special_intent = "qualified_complete"
            llm_output.end_reason = "All 7 eligibility criteria verified."
            return llm_output, diff

        # Guardrail: prevent premature termination if LLM tries to finish qualification early.
        if llm_output.should_end_call and self.state.disposition == "IN_PROGRESS":
            if llm_output.special_intent == "qualified_complete" or self.state.missing_fields:
                llm_output.should_end_call = False
                self.state.should_end_call = False

        return llm_output, diff

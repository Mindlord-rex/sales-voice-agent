"""Unit tests for EligibilityStateMachine covering all core rules and edge cases."""

from app.models import EligibilityUpdate, LLMTurnResponse
from app.state_machine import EligibilityStateMachine


def _turn(
    spoken: str = "Okay.",
    intent: str = "none",
    end: bool = False,
    lang: str = "English",
    **updates,
) -> LLMTurnResponse:
    return LLMTurnResponse(
        spoken_response=spoken,
        active_language=lang,  # type: ignore[arg-type]
        state_updates=EligibilityUpdate(**updates),
        special_intent=intent,  # type: ignore[arg-type]
        should_end_call=end,
    )


def test_out_of_order_and_multi_field_qualification():
    sm = EligibilityStateMachine("English")
    sm.apply_turn(_turn(identity_verified=True))

    # Customer gives property type, ownership, and loan amount in one turn out of order
    sm.apply_turn(
        _turn(
            property_type="commercial",
            ownership_status="joint",
            requested_loan_amount_lakhs=55,
        )
    )
    assert sm.state.disposition == "IN_PROGRESS"
    assert len(sm.state.missing_fields) == 4

    # Premature qualification attempt by LLM must be blocked deterministically
    res, _ = sm.apply_turn(_turn(intent="qualified_complete", end=True))
    assert res.should_end_call is False
    assert sm.state.disposition == "IN_PROGRESS"

    # Provide remaining 4 fields
    res, _ = sm.apply_turn(
        _turn(
            original_documents_available=True,
            occupation="self_employed",
            income_mode="bank",
            property_market_value_lakhs=120,
            tenure_years=10,
        )
    )
    assert sm.state.disposition == "QUALIFIED"
    assert res.should_end_call is True
    assert sm.state.missing_fields == []


def test_answer_revision_overwrites_prior_value():
    sm = EligibilityStateMachine("English")
    sm.apply_turn(_turn(identity_verified=True, requested_loan_amount_lakhs=40, tenure_years=5))
    assert sm.state.eligibility.requested_loan_amount_lakhs == 40
    assert sm.state.eligibility.tenure_years == 5

    # Customer changes mind
    _, diff = sm.apply_turn(_turn(requested_loan_amount_lakhs=65, tenure_years=12))
    assert sm.state.eligibility.requested_loan_amount_lakhs == 65
    assert sm.state.eligibility.tenure_years == 12
    assert diff["requested_loan_amount_lakhs"] == {"old": 40, "new": 65}
    assert diff["tenure_years"] == {"old": 5, "new": 12}


def test_immediate_disqualification_cases():
    # Agricultural property
    sm1 = EligibilityStateMachine()
    res1, _ = sm1.apply_turn(_turn(identity_verified=True, property_type="agricultural"))
    assert sm1.state.disposition == "DISQUALIFIED"
    assert res1.should_end_call is True

    # Missing original documents
    sm2 = EligibilityStateMachine()
    res2, _ = sm2.apply_turn(_turn(identity_verified=True, original_documents_available=False))
    assert sm2.state.disposition == "DISQUALIFIED"
    assert res2.should_end_call is True

    # Cash income
    sm3 = EligibilityStateMachine()
    res3, _ = sm3.apply_turn(_turn(identity_verified=True, occupation="salaried", income_mode="cash"))
    assert sm3.state.disposition == "DISQUALIFIED"
    assert res3.should_end_call is True

    # Tenure outside 3-15
    sm4 = EligibilityStateMachine()
    res4, _ = sm4.apply_turn(_turn(identity_verified=True, tenure_years=20))
    assert sm4.state.disposition == "DISQUALIFIED"
    assert res4.should_end_call is True


def test_over_75_lakhs_accept_and_decline():
    # Accept 75L cap -> proceeds and qualifies
    sm = EligibilityStateMachine()
    sm.apply_turn(_turn(identity_verified=True, requested_loan_amount_lakhs=95))
    assert sm.state.over_75L_offered is True
    assert sm.state.disposition == "IN_PROGRESS"

    sm.apply_turn(_turn(over_75L_decision="accepted_75L"))
    assert sm.state.eligibility.requested_loan_amount_lakhs == 75.0

    sm.apply_turn(
        _turn(
            property_type="residential",
            ownership_status="sole",
            original_documents_available=True,
            occupation="salaried",
            income_mode="bank",
            property_market_value_lakhs=150,
            tenure_years=7,
        )
    )
    assert sm.state.disposition == "QUALIFIED"

    # Decline 75L cap -> immediate disqualification
    sm_dec = EligibilityStateMachine()
    sm_dec.apply_turn(_turn(identity_verified=True, requested_loan_amount_lakhs=90))
    res_dec, _ = sm_dec.apply_turn(_turn(over_75L_decision="declined"))
    assert sm_dec.state.disposition == "DISQUALIFIED"
    assert res_dec.should_end_call is True


def test_loan_transfer_overrides_fresh_flow():
    sm = EligibilityStateMachine()
    sm.apply_turn(_turn(identity_verified=True, property_type="residential", ownership_status="sole"))
    res, _ = sm.apply_turn(_turn(existing_loan_detected=True, intent="loan_transfer"))
    assert sm.state.disposition == "LOAN_TRANSFER"
    assert res.should_end_call is True
    assert res.special_intent == "loan_transfer"


def test_callback_scheduled():
    sm = EligibilityStateMachine()
    res, _ = sm.apply_turn(_turn(callback_requested=True, callback_time="Tomorrow at 5 PM"))
    assert sm.state.disposition == "CALLBACK_SCHEDULED"
    assert res.should_end_call is True

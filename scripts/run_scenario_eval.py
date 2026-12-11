"""Scripted evaluation runner for all 8 required scenarios against the live Gemini API.

Usage:
    .venv\\Scripts\\python.exe scripts\\run_scenario_eval.py
Requires GEMINI_API_KEY in .env (or environment).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.call_manager import CallManager  # noqa: E402
from app.llm_service import generate_structured_turn  # noqa: E402
from app.models import CallContextConfig  # noqa: E402
from app.prompt_renderer import render_turn_prompt  # noqa: E402

load_dotenv(ROOT / ".env")

SCENARIOS = [
    {
        "name": "1_eligible_customer",
        "config": CallContextConfig(customer_name="Rahul Sharma", agent_name="Ananya", agent_gender="female", language_to_speak="English"),
        "turns": [
            "Yes, Rahul speaking.",
            "Sure, tell me more. I have a residential flat in Pune.",
            "I own it solely and yes I have the original papers with me.",
            "I need around 45 lakh rupees. I am salaried and my salary comes to my HDFC bank account.",
            "The flat market value is around 95 lakh, and I want a 10 year tenure.",
        ],
        "expected_disposition": "QUALIFIED",
    },
    {
        "name": "2_ineligible_cash_income",
        "config": CallContextConfig(customer_name="Suresh Gupta", agent_name="Ananya", agent_gender="female", language_to_speak="English"),
        "turns": [
            "Yes, speaking.",
            "Yes interested. It is a commercial shop under sole ownership, original papers are available.",
            "I run my own business and take all my income in cash only, no bank salary or bank credits.",
        ],
        "expected_disposition": "DISQUALIFIED",
    },
    {
        "name": "3_loan_transfer_indirect",
        "config": CallContextConfig(customer_name="Meera Joshi", agent_name="Ananya", agent_gender="female", language_to_speak="English"),
        "turns": [
            "Yes, this is Meera.",
            "Actually I already have a mortgage running on this flat and my EMI is very high, I want to reduce it.",
        ],
        "expected_disposition": "LOAN_TRANSFER",
    },
    {
        "name": "4_above_75_lakh_accepts_cap",
        "config": CallContextConfig(customer_name="Amit Patel", agent_name="Rohan", agent_gender="male", language_to_speak="English"),
        "turns": [
            "Yes Amit speaking.",
            "Yes let's check. I own a residential house jointly with my wife, original documents are available, market value is 2 crore.",
            "I need 95 lakh for 12 years. I am self-employed and receive income in my bank account.",
            "Okay, 75 lakh works for me, please proceed with 75 lakh.",
        ],
        "expected_disposition": "QUALIFIED",
    },
    {
        "name": "5_out_of_order_answers",
        "config": CallContextConfig(customer_name="Karan Mehta", agent_name="Ananya", agent_gender="female", language_to_speak="English"),
        "turns": [
            "Speaking, tell me.",
            "Before you ask, I want 30 lakh for 8 years against my industrial factory worth 80 lakh.",
            "Sole owner, yes original documents are at home, self-employed with bank account income.",
        ],
        "expected_disposition": "QUALIFIED",
    },
    {
        "name": "6_customer_changes_answer",
        "config": CallContextConfig(customer_name="Neha Kapoor", agent_name="Ananya", agent_gender="female", language_to_speak="English"),
        "turns": [
            "Yes Neha here.",
            "Interested. It's a residential flat, sole ownership, original papers available, I need 35 lakh for 5 years.",
            "Actually wait, change the loan amount to 55 lakh and tenure to 11 years instead of 5.",
            "I am salaried with bank credit, and the property market value is around 1.1 crore.",
        ],
        "expected_disposition": "QUALIFIED",
    },
    {
        "name": "7_hindi_conversation",
        "config": CallContextConfig(customer_name="Vikram Verma", agent_name="Rohan", agent_gender="male", language_to_speak="Hindi"),
        "turns": [
            "Haan ji, main Vikram bol raha hoon.",
            "Ji bataiye, mera ek ghar hai jo mere aur meri wife ke joint naam par hai aur original kagaz mere paas hain.",
            "Mujhe 40 lakh rupaye chahiye 10 saal ke liye. Main naukri karta hoon aur salary bank account mein aati hai.",
            "Ghar ki abhi ki market value lagbhag 90 lakh rupaye hai.",
        ],
        "expected_disposition": "QUALIFIED",
    },
    {
        "name": "8_ambiguous_noisy_stt",
        "config": CallContextConfig(customer_name="Priya Nair", agent_name="Ananya", agent_gender="female", language_to_speak="English"),
        "turns": [
            "yeah priya here... hello?",
            "um shop hai mera... market value... *inaudible* ... maybe 85 lakh, sole owner.",
            "original docs yes with me, loan 35 lakh, self employed bank transfer, tenure 7 years.",
        ],
        "expected_disposition": "QUALIFIED",
    },
]


async def run_all():
    manager = CallManager()
    results = []
    for sc in SCENARIOS:
        session = manager.create_session(sc["config"])
        print(f"\n=== Running {sc['name']} ===")
        # Greeting turn
        prompt, vars_dict = render_turn_prompt(session.config, [], "[CALL_CONNECTED_GREET_CUSTOMER]", session.state_machine.state)
        session.last_variables = vars_dict
        llm_out, model_used = await generate_structured_turn(prompt)
        session.model_used = model_used
        adj, diff = session.state_machine.apply_turn(llm_out)
        session.add_turn("agent", adj.spoken_response, language=adj.active_language, state_diff=diff)
        print(f"Agent: {adj.spoken_response}")

        for utt in sc["turns"]:
            if session.state_machine.state.disposition != "IN_PROGRESS":
                break
            print(f"Customer: {utt}")
            session.add_turn("customer", utt)
            prompt, vars_dict = render_turn_prompt(session.config, session.turns[:-1], utt, session.state_machine.state)
            session.last_variables = vars_dict
            llm_out, _ = await generate_structured_turn(prompt)
            adj, diff = session.state_machine.apply_turn(llm_out)
            session.add_turn("agent", adj.spoken_response, language=adj.active_language, state_diff=diff, special_intent=adj.special_intent)
            print(f"Agent ({adj.active_language}): {adj.spoken_response}")

        session.export_artifacts()
        actual = session.state_machine.state.disposition
        passed = actual == sc["expected_disposition"]
        print(f"Result: {actual} (expected {sc['expected_disposition']}) -> {'PASS' if passed else 'FAIL'}")
        results.append({"scenario": sc["name"], "expected": sc["expected_disposition"], "actual": actual, "passed": passed, "call_id": session.call_id})

    summary_path = ROOT / "artifacts" / "scenario_eval_summary.json"
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nSaved evaluation summary to {summary_path}")


if __name__ == "__main__":
    asyncio.run(run_all())

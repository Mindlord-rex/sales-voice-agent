# Testing Plan & Prompt/Logic Iteration Log

## 1. Scenarios Covered
The agent is evaluated across the 8 required scenarios plus edge cases (silent pauses, interruptions/barge-in, interest-rate questions, and suspicious customers):

1. **Fully Eligible Customer (English):** Residential flat, sole ownership, original docs available, ₹45L loan, salaried + bank income, ₹95L market value, 10-year tenure → `QUALIFIED`.
2. **Ineligible Customer (Cash Income / Agricultural / Missing Docs / Bad Tenure):** Immediate polite disqualification and call termination → `DISQUALIFIED`.
3. **Existing-Loan / Loan-Transfer Customer (Direct & Indirect):** Mentioning an existing mortgage or wanting to lower current EMI → `LOAN_TRANSFER` without continuing fresh-loan questions.
4. **Loan Amount Above ₹75 Lakh:** Requesting ₹95L → agent explains ₹75L cap; customer accepts ₹75L → `QUALIFIED` (or declines → `DISQUALIFIED`).
5. **Out-of-Order & Multi-Field Answers:** Providing loan amount, tenure, property value, and property type in one early turn → captures all provided slots and asks only for the missing ones.
6. **Customer Changing Answers:** Revising loan amount (₹35L → ₹55L) and tenure (5 → 11 years) mid-call → state overwrites prior values cleanly and logs `state_diff`.
7. **Hindi / Hinglish Customer:** Conversing in Hindi/Hinglish with gender-matched grammar (`Rohan` / `male` or `Ananya` / `female`) → `QUALIFIED`.
8. **Ambiguous / Imperfectly Transcribed Responses:** Garbled or partial speech-to-text transcripts (`*inaudible*`, cut-off numbers) → agent politely asks for targeted clarification rather than guessing.

---

## 2. Architecture Safeguards Implemented From Initial Analysis
Before running live voice evaluations, several failure modes commonly seen in pure prompt-only voice agents were eliminated structurally:

- **Failure Mode 1 — Premature Qualification or Skipped Fields:**
  - *Risk:* LLMs sometimes say "a senior expert will call you" after collecting only 5 or 6 of the 7 fields when the customer goes off-topic.
  - *Fix:* `EligibilityStateMachine.apply_turn()` enforces a hard Python gate (`compute_missing_fields`) that overrides `should_end_call` back to `False` if any of the 7 fields are missing and feeds `missing_fields` into `[AUTHORITATIVE_CALL_STATE]` on the next turn.
- **Failure Mode 2 — Continuing Fresh-Loan Flow After Indirect Loan-Transfer Mentions:**
  - *Risk:* Customers saying "I want to reduce my current EMI" instead of "loan transfer" can get asked fresh-loan eligibility questions.
  - *Fix:* Prompt rule #1 + `special_intent = "loan_transfer"` / `existing_loan_detected` priority check in `state_machine.py` immediately terminates the fresh-loan flow and routes to `LOAN_TRANSFER`.
- **Failure Mode 3 — Unnatural Hindi TTS Pronunciation:**
  - *Risk:* Romanized Hinglish in Hindi neural voices (`hi-IN-SwaraNeural` / `MadhurNeural`) can be mispronounced.
  - *Fix:* System prompt instructs Gemini to render Hindi words in Devanagari while keeping standard English banking loanwords ("Loan Against Property", "EMI", "lakh", "bank account") cleanly separated.

---

## 3. Live Evaluation & Voice Recording Checklist
*(Run `.venv\Scripts\python.exe scripts\run_scenario_eval.py` once `GEMINI_API_KEY` is added to `.env`, then record live voice runs in the UI at `http://localhost:8000`.)*

| Scenario | Scripted Eval Status | Live Voice Call ID | Recording Link | Transcript Link | Observed Issues & Refinements |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1. Eligible Customer (English) | Pending API key | — | — | — | — |
| 2. Ineligible Customer | Pending API key | — | — | — | — |
| 3. Loan Transfer | Pending API key | — | — | — | — |
| 4. > ₹75L Cap Negotiation | Pending API key | — | — | — | — |
| 5. Out-of-Order Answers | Pending API key | — | — | — | — |
| 6. Changing Answers | Pending API key | — | — | — | — |
| 7. Hindi / Hinglish Customer | Pending API key | — | — | — | — |
| 8. Noisy / Ambiguous STT | Pending API key | — | — | — | — |

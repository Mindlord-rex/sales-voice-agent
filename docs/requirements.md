# Aangan Capital — Outbound LAP Voice Agent Requirements

## 1. Objective
Build a natural, professional, and advisory AI-powered outbound voice agent for **Aangan Capital**'s **Loan Against Property (LAP)** qualification process.

- Contacts existing Aangan Capital customers.
- Informs them about a pre-approved Loan Against Property offer of up to **₹75,00,000 (₹75 lakh)**.
- Conducts a preliminary eligibility assessment.
- Qualifies interested customers and arranges a callback from a **senior loan expert** who will explain exact interest rates and proceed with the application.

---

## 2. Conversation Requirements
The agent must:
- Greet the customer professionally and verify that it is speaking with the correct person.
- If the customer is busy, acknowledge this and ask for a preferred callback time.
- Once identity is verified, explain the LAP offer of up to ₹75 lakh.
- Conduct the preliminary eligibility assessment through natural conversation.
- Support both **English** and **Hindi** conversations.
- Sound like a real, helpful telecaller rather than reading a rigid questionnaire.

---

## 3. Eligibility Assessment (7 Required Data Points)
The agent must collect and validate all seven data points:

1. **Property Type:** Residential (house/flat), Commercial (shop/office), or Industrial (factory). *Agricultural property is not eligible.*
2. **Ownership Status:** Sole ownership or joint ownership. *Both are eligible.*
3. **Document Availability:** The customer must have the original property documents available for verification.
4. **Loan Amount:** The requested loan amount must be **₹75 lakh or less**.
5. **Occupation and Income Mode:** Salaried or self-employed; income must be received through a **bank**. *Cash income is not eligible.*
6. **Market Value:** Capture the estimated current market value of the property.
7. **Tenure:** Requested repayment period must be between **3 and 15 years**.

### Collection Behavior
- Capture information even when provided out of sequence.
- Remember previously provided answers and do not unnecessarily re-ask answered questions.
- Clarify incomplete, ambiguous, or unclear information naturally.

---

## 4. Business Rules & Special Situations

### 4.1 Immediate Disqualification
If an answer violates an eligibility requirement, politely explain that they do not meet the criteria for this particular offer at this time and end the conversation. Disqualifying cases include:
- Agricultural property.
- Original property documents unavailable.
- Cash-based income.
- Loan amount exceeding ₹75 lakh when the customer declines the ₹75 lakh maximum alternative.
- Tenure outside the 3–15-year range.

### 4.2 Loan Transfer Detection
- If the customer mentions an existing loan against the property, an existing property loan, or a desire to reduce their current EMI, recognize this as a **loan-transfer requirement**.
- Inform the customer that a **loan-transfer specialist** will contact them shortly and end the conversation.
- Do **not** continue the fresh-loan qualification flow.

### 4.3 Loan Amount Above ₹75 Lakh
- Explain that the maximum available offer is ₹75 lakh and ask whether the customer would like to proceed with ₹75 lakh.
- If they agree, continue qualification using ₹75 lakh as their requested amount.
- If they decline, politely end the conversation.

### 4.4 Successful Preliminary Qualification
- May only complete after **all 7 data points** are collected and satisfy eligibility criteria.
- Return to any unanswered/skipped questions before completing qualification.
- Inform the customer that a **senior loan expert** will call shortly to discuss exact interest rates and next steps.
- **Never** claim the loan is finally approved or guarantee a particular interest rate.

---

## 5. Required Context Variables
The agent's instructions/prompt must account for these 11 context variables and adhere to configured gender and selected language:

- `company_name`
- `customer_name`
- `agent_name`
- `agent_gender`
- `current_date`
- `current_day`
- `current_time`
- `additional_context_from_rag`
- `language_to_speak`
- `conversation_history`
- `customer_utterance`

---

## 6. Natural Conversation, Edge Cases & Guardrails
The agent must handle realistic non-linear behavior, not just Yes/No inputs:
- Multiple answers in a single sentence.
- Out-of-sequence answers.
- Changing previously provided answers.
- Incorrect or incomplete speech-to-text (STT) transcripts.
- Hindi-English code-switching and Hinglish.
- Unrelated questions.
- Questions about interest rates, processing fees, or other product details.
- Customers confused about the offer.
- Interruptions (barge-in).
- Long pauses, silence, and unclear responses.
- Refusal to share information.
- Requests to speak to a human.
- Suspicious customers questioning the call's legitimacy.
- Busy customers or callback requests.
- Misunderstandings about the ₹75 lakh limit.
- Indirect mentions of an existing loan rather than an explicit transfer request.

**Strict Anti-Hallucination Rule:** Do not invent product details, interest rates, processing fees, minimum property valuations, LTV rules, or eligibility criteria that have not been provided.

---

## 7. Technical & Functional Expectations
- **Budget:** Strictly **₹0**. No paid APIs, subscriptions, paid services, or paid hosting. Prefer genuinely free tiers, free open-source tools, and local execution where practical. Document all free-tier limitations before committing to services.
- **Functionality:** Must be a genuinely functional voice-agent demonstration (not a text-only chatbot or static UI). Users must be able to speak, hear natural spoken responses, and inspect the conversation transcript and qualification results.

---

## 8. Testing Requirements
Test against realistic conversations (including at least one Hindi conversation), retain audio recordings and transcripts, identify failures, refine prompt/logic, and rerun affected scenarios:

1. Fully eligible customer.
2. Ineligible customer.
3. Existing-loan / loan-transfer customer.
4. Customer requesting more than ₹75 lakh.
5. Customer providing eligibility answers out of order.
6. Customer changing answers.
7. Hindi-speaking customer.
8. Customer giving ambiguous or imperfectly transcribed responses.

---

## 9. Final Deliverables
1. Complete system prompt used by the voice agent.
2. Working voice-agent demonstration.
3. Publicly accessible links to call recordings (accessible to anyone with the link; use fictional customer details).
4. Corresponding conversation logs and transcripts.
5. Short explanation of the situations considered during testing.
6. Explanation of what was changed in the prompt/logic after testing and why.

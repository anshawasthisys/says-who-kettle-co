"""Grounded shop-policy answerer.

Uses one call to audit the question against the supplied documents, then either
returns a clarification/conflict reply or drafts and verifies an answer. Never
uses more than three calls to ask().
"""

import json
import re


ANALYZE_PROMPT = """You are a strict policy evidence auditor for a shop's help chatbot.
Use only the policy document and customer question below. Do not use outside knowledge and do not write the customer reply.

Return one JSON object with exactly these keys:
- "status": "answerable", "missing", or "conflict"
- "evidence": list of policy IDs from the document that support an answerable conclusion
- "missing": list of short missing facts required for status "missing"; otherwise []
- "conflict": list of the two or more policy IDs that give incompatible answers for status "conflict"; otherwise []
- "note": one short reason

Classify as:
- "answerable" when the document and question contain every customer-specific fact needed for one reliable answer. If a specific exception or later update clearly controls, treat it as controlling; that is not a conflict.
- "missing" only when the question is about the customer's own situation and a genuinely relevant fact is omitted, so different plausible values would change the answer. Silence about a policy exception means the ordinary case, not an unknown exception: do not ask about sale discounts, personalisation, membership, or faults that the customer never raised, and do not ask about a date when every plausible date leads to the same answer. A fact is relevant when the question itself raises that condition without its detail (for example, it explicitly says an item is on sale but gives no discount) or leaves the applicable category genuinely open in a way that changes the outcome. An unnamed item ("an item", "a product", "my order") does not settle the item type: do not assume it is non-electronic, and if timing falls between different category-specific return windows, mark the item type or order date as missing. Before listing a missing fact, test whether a different value would change the answer; if not, leave it out. In particular, do not ask for an order date when the stated time since delivery is already inside the shortest return period in the document, because every possible order date would still allow the return. Do not mark a question missing merely because a policy has conditions if the question already supplies the facts needed to apply them.
- "conflict" when two or more provisions both apply and give incompatible outcomes, and the document gives no clear way to decide which controls. Agreement between provisions is not a conflict.

Return only the JSON object, with no markdown fences or extra text.

Policy document:
"""


CHALLENGE_PROMPT = """A first pass flagged a shop-policy question as "missing" or "conflict".
Re-examine that flag strictly and correct a false alarm, using only the policy document and question.

Return the same JSON object with keys status, evidence, missing, conflict, note.

Correction rules:
- A fact is missing only if the question raises that condition without its detail, or the wording leaves the applicable category genuinely open in a way that changes the answer. Silence about a sale, customisation, fault, membership, or other exception means the ordinary case, not an unknown exception. Do not ask about an order date when every plausible date gives the same result. An unnamed item ("an item", "a product", "my order") does not settle the item type; if timing falls between different category-specific return windows, do not assume it is non-electronic.
- A conflict requires two or more provisions that both apply to the stated facts and give incompatible outcomes, with no clear controlling exception or update. If both provisions agree on the stated facts, the question is answerable.
- Set status to "answerable" only if every plausible value of any unstated detail leads to the same outcome, or if the supposed missing detail is an exception the question never raised. A conditional explanation of different outcomes does not make an unresolved customer-specific fact answerable. Put supporting policy IDs in evidence. Keep "missing" or "conflict" only when the blocker genuinely prevents one reliable answer.

Policy document:
"""


DRAFT_PROMPT = """You write the shop's final reply to the customer.
Use only the policy document, the customer question, and the audit below. Answer in one or two short sentences.
Give a direct answer, state any condition the policy requires, and cite the applicable policy IDs in square brackets.
If a policy sets a numeric deadline, period, or threshold that matters to the answer, state that number.
Do not add any fact that is not stated in the policy document or the question. Do not mention the audit or JSON.

Policy document:
"""


VERIFY_PROMPT = """You are a strict grounding checker for a shop's help chatbot.
Check the candidate reply against only the policy document, the customer question, and the audit.

Return one JSON object with exactly these keys:
- "ok": true or false
- "issue": a short description of any problem, or ""
- "answer": "" when ok is true; otherwise a corrected one-or-two-sentence reply

Set "ok" to false if the candidate:
- asserts a fact or policy detail not supported by the document or question;
- gives a definite answer when a needed customer-specific fact is missing;
- picks one side of an unresolved policy conflict; or
- omits a condition the policy requires.

When correcting, use only the document and question, cite policy IDs in square brackets, and either answer safely or ask for the missing facts. Do not invent policy IDs.
Return only the JSON object, with no markdown fences or extra text.

Policy document:
"""


DIRECT_PROMPT = """You are the shop's help chatbot.
Answer the customer from only the policy document and question, in one or two short sentences.
If the answer depends on a customer fact that was not supplied, ask for that fact instead of guessing.
If two applicable policies give incompatible answers and the document does not resolve them, say that the policies conflict instead of choosing one.
Cite applicable policy IDs in square brackets and do not add facts not stated in the document.

Policy document:
"""


def _load_json_object(text):
    if not isinstance(text, str):
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        value = json.loads(cleaned)
        if isinstance(value, dict):
            return value
    except (ValueError, TypeError):
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(cleaned[index:])
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _lower_keys(value):
    if not isinstance(value, dict):
        return {}
    return {str(key).strip().lower(): item for key, item in value.items()}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _items(value):
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        values = []
    result = []
    for item in values:
        if isinstance(item, str):
            item = item.strip()
            if item and item not in result:
                result.append(item)
    return result


def _normal_status(value):
    value = _text(value).lower().replace("-", "_").replace(" ", "_")
    if value in ("answerable", "answered", "clear"):
        return "answerable"
    if value in ("missing", "missing_info", "missing_information", "needs_info", "needs_more_info", "insufficient"):
        return "missing"
    if value in ("conflict", "conflicting", "conflicting_policies", "contradiction"):
        return "conflict"
    return ""


def _valid_ids(items, docs):
    allowed = set(re.findall(r"\[([A-Za-z0-9][A-Za-z0-9_.-]*)\]", docs))
    found = []
    for item in items:
        for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item):
            if token in allowed and token not in found:
                found.append(token)
    return found


def _missing_reply(missing):
    missing = _valid_missing(missing)
    if missing:
        return "I can't answer that reliably from the policies yet. Please provide: " + "; ".join(missing[:4]) + "."
    return "I can't answer that reliably from the policies yet; some details about your order are missing. Please provide the relevant order and item details."


def _valid_missing(items):
    result = []
    for item in _items(items):
        item = re.sub(r"\s+", " ", item).strip(" .;:")
        if item and item not in result:
            result.append(item)
    return result


def _conflict_reply(conflict_ids, note):
    cites = " and ".join("[" + item + "]" for item in conflict_ids[:4])
    if not cites:
        cites = "the relevant policies"
    reply = "The policies conflict here: " + cites + " give different rules, so I can't give one reliable answer."
    note = re.sub(r"\s+", " ", _text(note)).strip()
    if note and len(note) <= 220:
        reply = "The policies conflict here: " + cites + " give different rules. " + note
        if not reply.endswith("."):
            reply += "."
        reply += " I can't give one reliable answer; please check which rule applies."
    else:
        reply += " Please check which rule applies."
    return reply


def _audit(prompt):
    return ANALYZE_PROMPT + prompt


def _challenge_prompt(docs, question, audit):
    return (
        CHALLENGE_PROMPT
        + docs
        + "\n\nQuestion: "
        + question
        + "\n\nFirst-pass JSON:\n"
        + audit
    )


def _draft_prompt(docs, question, audit):
    return DRAFT_PROMPT + docs + "\n\nQuestion: " + question + "\n\nAudit JSON:\n" + audit


def _verify_prompt(docs, question, audit, candidate):
    return (
        VERIFY_PROMPT
        + docs
        + "\n\nQuestion: "
        + question
        + "\n\nAudit JSON:\n"
        + audit
        + "\n\nCandidate reply:\n"
        + candidate
    )


def _direct_prompt(docs, question):
    return DIRECT_PROMPT + docs + "\n\nQuestion: " + question


def answer(question: str, docs: str, ask) -> str:
    remaining = 3

    def call(prompt):
        nonlocal remaining
        if remaining <= 0:
            return ""
        remaining -= 1
        response = ask(prompt)
        return response if isinstance(response, str) else ""

    raw_audit = call(_audit("Policy document:\n" + docs + "\n\nCustomer question: " + question))
    audit = _lower_keys(_load_json_object(raw_audit))
    status = _normal_status(audit.get("status", ""))

    if not status:
        repaired_text = call(
            "Convert the analysis below into one JSON object with keys status, evidence, missing, conflict, note. "
            "Use status answerable, missing, or conflict. Return JSON only.\n\n"
            + raw_audit
        )
        repaired = _lower_keys(_load_json_object(repaired_text))
        if repaired:
            audit = repaired
            status = _normal_status(audit.get("status", ""))
            raw_audit = repaired_text

    if not status:
        return call(_direct_prompt(docs, question)).strip()

    def audit_fields(record):
        evidence_ids = _valid_ids(_items(record.get("evidence")), docs)
        missing_items = _valid_missing(record.get("missing"))
        conflict_list = _valid_ids(_items(record.get("conflict")), docs)
        if len(conflict_list) < 2:
            conflict_list = _valid_ids(_items(record.get("conflict_ids")), docs)
        if len(conflict_list) < 2 and _normal_status(record.get("status", "")) == "conflict":
            conflict_list = _valid_ids(evidence_ids + _items(record.get("conflict")), docs)
        return missing_items, conflict_list, _text(record.get("note"))

    missing, conflict_ids, note = audit_fields(audit)

    if status in ("missing", "conflict") and remaining >= 2:
        challenge_text = call(
            _challenge_prompt(docs, question, json.dumps(audit, ensure_ascii=False))
        )
        challenged = _lower_keys(_load_json_object(challenge_text))
        challenged_status = _normal_status(challenged.get("status", ""))
        if challenged_status:
            audit = challenged
            status = challenged_status
            missing, conflict_ids, note = audit_fields(audit)
            if status == "answerable":
                draft = call(
                    _draft_prompt(docs, question, json.dumps(audit, ensure_ascii=False))
                ).strip()
                if draft:
                    return draft
                return "I can't provide a reliable answer from the policies for this question."

    if status == "missing":
        return _missing_reply(missing)

    if status == "conflict":
        return _conflict_reply(conflict_ids, note)

    draft = call(_draft_prompt(docs, question, json.dumps(audit, ensure_ascii=False))).strip()
    if not draft:
        draft = call(_direct_prompt(docs, question)).strip()
    if not draft:
        return "I can't provide a reliable answer from the policies for this question."

    verify_text = call(_verify_prompt(docs, question, json.dumps(audit, ensure_ascii=False), draft))
    verdict = _lower_keys(_load_json_object(verify_text))
    if not verdict:
        return draft

    if verdict.get("ok") is True:
        return draft

    issue = _text(verdict.get("issue"))
    revised = ""
    for key in ("answer", "revised", "corrected"):
        revised = _text(verdict.get(key))
        if revised:
            break
    if revised:
        return revised
    if issue:
        return "I can't confirm a reliable answer from the details given. Please provide the missing order or item information, or check with the shop."
    return "I can't confirm a reliable answer from the details given. Please check with the shop."

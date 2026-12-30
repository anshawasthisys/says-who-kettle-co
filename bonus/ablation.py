#!/usr/bin/env python3
"""Ablation study: run the original 10 questions with the verifier disabled."""

import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

# --- Copied constants and helpers from main.py ---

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
- "conflict" only when two or more provisions both apply and reach incompatible outcomes for the stated facts, and the document gives no clear way to decide which controls. Check every provision that addresses the same subject, including help pages and general policies. For each provision, determine the actual outcome for the stated facts; if all give the same result (for example, all say free or all say not free), there is no conflict even if their wording or thresholds differ. A conflict needs one provision to permit or require something and another to forbid or contradict it.

Return only the JSON object, with no markdown fences or extra text.

Policy document:
"""

DRAFT_PROMPT = """You write the shop's final reply to the customer.
Use only the policy document, the customer question, and the audit below. Answer in one or two short sentences.
Give a direct answer, state any condition the policy requires, and cite the applicable policy IDs in square brackets.
If a policy sets a numeric deadline, period, or threshold that matters to the answer, state that number.
Do not add any fact that is not stated in the policy document or the question. Do not mention the audit or JSON.

Policy document:
"""

VERIFY_PROMPT = """You are a strict grounding checker and independent policy auditor for a shop's help chatbot.
Check the candidate reply against only the policy document, the customer question, and the earlier audit.

First audit the question independently; do not assume the earlier audit is correct. Find every policy that bears on the question's subject and compare what each one requires for the stated facts. Do not stop after finding the first matching policy.

Then return one JSON object with exactly these keys:
- "status": "answerable", "missing", or "conflict"
- "ok": true or false
- "issue": a short description of any problem, or ""
- "answer": "" when the candidate is safe; otherwise a corrected one-or-two-sentence reply
- "missing": list of missing facts when status is "missing", otherwise []
- "conflict": list of conflicting policy IDs when status is "conflict", otherwise []
- "note": one short reason

Independently classify:
- "missing" if the question raises a condition without its detail, or an unnamed item and timing leaves the applicable category open, and the outcomes differ. Do not mark a question missing merely because an unmentioned exception exists; silence is the ordinary case. Do not ask for an order date when every plausible date gives the same result.
- "conflict" only if two or more applicable provisions reach incompatible outcomes for the stated facts (one permits or requires something while another forbids or contradicts it) and no clear controlling exception or update resolves them. Check every relevant threshold or rule, not just the first one. If all applicable provisions reach the same outcome for the stated facts, there is no conflict even if their thresholds or wording differ.
- "answerable" only when the stated facts support one reliable answer. State any policy condition that qualifies it.

Set "ok" to false if the candidate asserts an unsupported fact, is definite when status is missing, picks a side when status is conflict, refuses or asks for facts when status is answerable, or omits a required condition. When correcting, use only the document and question, cite policy IDs in square brackets, and either answer safely, ask for the missing facts, or name the conflict. Do not invent policy IDs.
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

MISSING_TEMPLATE = """Reply to the customer in one or two short sentences using only the policy document and question.
The question cannot be answered yet because the following missing facts were identified: {missing}.
State that the answer depends on these facts and ask the customer to provide them.
If the audit note gives a concise reason, include it. Do not cite policy IDs. Do not guess.

Policy document:
{docs}

Question: {question}

Audit note: {note}
"""

CONFLICT_TEMPLATE = """Reply to the customer in one or two short sentences using only the policy document and question.
Two or more policies conflict: {conflicts}.
State that the policies give different rules and you cannot give one reliable answer.
If the audit note gives a concise reason, include it. Do not cite policy IDs. Do not pick a side.

Policy document:
{docs}

Question: {question}

Audit note: {note}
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
    index = 0
    last = None
    while index < len(cleaned):
        start = cleaned.find("{", index)
        if start < 0:
            break
        try:
            value, consumed = decoder.raw_decode(cleaned[start:])
        except ValueError:
            index = start + 1
            continue
        if isinstance(value, dict):
            last = value
        index = start + consumed
    return last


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


def _valid_missing(items):
    result = []
    for item in _items(items):
        item = re.sub(r"\s+", " ", item).strip(" .;:")
        if item and item not in result:
            result.append(item)
    return result


def _missing_reply(missing):
    missing = _valid_missing(missing)
    if missing:
        return "I can't answer that reliably from the policies yet. Please provide: " + "; ".join(missing[:4]) + "."
    return "I can't answer that reliably from the policies yet; some details about your order are missing. Please provide the relevant order and item details."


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


def _audit_prompt(docs, question):
    return ANALYZE_PROMPT + "Policy document:\n" + docs + "\n\nCustomer question: " + question


def _draft_prompt(docs, question, audit_json):
    return DRAFT_PROMPT + docs + "\n\nQuestion: " + question + "\n\nAudit JSON:\n" + audit_json


def _verify_prompt(docs, question, audit_json, candidate):
    return (
        VERIFY_PROMPT
        + docs
        + "\n\nQuestion: "
        + question
        + "\n\nAudit JSON:\n"
        + audit_json
        + "\n\nCandidate reply:\n"
        + candidate
    )


def _direct_prompt(docs, question):
    return DIRECT_PROMPT + docs + "\n\nQuestion: " + question


# --- Ablated answer function (no verifier) ---

def answer_ablated(question: str, docs: str, ask) -> str:
    """Ablated version: audit -> template/draft -> return (no verifier)."""
    # 1. Audit
    audit_prompt = _audit_prompt(docs, question)
    audit_raw = ask(audit_prompt)
    audit = _load_json_object(audit_raw)
    if audit is None:
        audit = {}
    audit = _lower_keys(audit)
    status = _normal_status(audit.get("status", ""))

    if not status:
        # Try repair
        repaired_text = ask(
            "Convert the analysis below into one JSON object with keys status, evidence, missing, conflict, note. "
            "Use status answerable, missing, or conflict. Return JSON only.\n\n"
            + audit_raw
        )
        repaired = _load_json_object(repaired_text)
        if repaired:
            repaired = _lower_keys(repaired)
            status = _normal_status(repaired.get("status", ""))
            audit = repaired

    if not status:
        return ask(_direct_prompt(docs, question)).strip()

    # Extract fields
    missing_items = _valid_missing(audit.get("missing"))
    conflict_ids = _valid_ids(_items(audit.get("conflict")), docs)
    if len(conflict_ids) < 2:
        conflict_ids = _valid_ids(_items(audit.get("conflict_ids")), docs)
    if len(conflict_ids) < 2 and _normal_status(audit.get("status", "")) == "conflict":
        evidence_ids = _valid_ids(_items(audit.get("evidence")), docs)
        conflict_ids = _valid_ids(evidence_ids + _items(audit.get("conflict")), docs)
    note = _text(audit.get("note"))

    if status == "missing":
        template = MISSING_TEMPLATE.format(
            docs=docs,
            question=question,
            missing="; ".join(missing_items),
            note=note,
        )
        return ask(template)
    if status == "conflict":
        template = CONFLICT_TEMPLATE.format(
            docs=docs,
            question=question,
            conflicts=", ".join(conflict_ids),
            note=note,
        )
        return ask(template)
    # answerable
    draft_prompt = _draft_prompt(docs, question, json.dumps(audit, ensure_ascii=False))
    candidate = ask(draft_prompt).strip()
    if not candidate:
        candidate = ask(_direct_prompt(docs, question)).strip()
    if not candidate:
        return "I can't provide a reliable answer from the policies for this question."
    return candidate


# --- Main ablation runner ---

RATE_LIMIT_DELAY = 10


def request(prompt, model, api_key):
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 1000},
    }
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
        return "".join(part.get("text", "") for part in data["candidates"][0]["content"]["parts"]).strip()
    except urllib.error.HTTPError as error:
        if error.code in (429, 503):
            raise RuntimeError(f"Transient Gemini HTTP {error.code}") from None
        raise RuntimeError(f"Gemini HTTP {error.code}") from None


def main():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise SystemExit("GEMINI_API_KEY is not set")
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

    # Load policies
    docs = (ROOT / "policies.md").read_text(encoding="utf-8")

    # Load original questions (O1-O10)
    with (ROOT / "questions.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        questions = [row for row in reader if row["id"].startswith("O")]

    def generate(prompt):
        for attempt in range(8):
            try:
                return request(prompt, model, api_key)
            except RuntimeError as error:
                if "Transient" not in str(error) or attempt == 7:
                    raise
                time.sleep(70 if "429" in str(error) else 10)

    # Load baseline from results/baseline.csv for reference
    baseline_map = {}
    with (ROOT / "results" / "baseline.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            baseline_map[row["id"]] = row["baseline"]

    # Load fixed solution from results/original.csv
    fixed_map = {}
    with (ROOT / "results" / "original.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            fixed_map[row["id"]] = row["solution"]

    outputs = []
    for row in questions:
        qid = row["id"]
        question = row["question"]
        calls = 0

        def ask(prompt):
            nonlocal calls
            calls += 1
            if calls > 3:
                raise RuntimeError("Limit exceeded: three calls per question.")
            return generate(prompt)

        ablated = answer_ablated(question, docs, ask)
        baseline = baseline_map.get(qid, "")
        fixed = fixed_map.get(qid, "")

        outputs.append({
            "id": qid,
            "type": row["type"],
            "question": question,
            "baseline": baseline,
            "fixed_solution": fixed,
            "ablated_solution": ablated,
            "calls": calls,
            "model": model,
        })
        print(f"{qid} ablated saved ({calls} calls)")
        time.sleep(RATE_LIMIT_DELAY)

    # Write results
    out_path = HERE / "ablation_results.csv"
    fieldnames = ["id", "type", "question", "baseline", "fixed_solution", "ablated_solution", "calls", "model"]
    with out_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(outputs)
    print(f"Ablation results written to {out_path}")


if __name__ == "__main__":
    main()

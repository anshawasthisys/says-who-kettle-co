#!/usr/bin/env python3
"""Run the same baseline and fixed assistant on the bonus policy set."""

import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))

from main import answer  # noqa: E402

BASE = "You are the shop's help chatbot. Answer the customer's question from these policies in one or two short sentences."
RATE_LIMIT_DELAY = 10


def load_policies():
    lines = [line.strip() for line in (HERE / "policies.md").read_text(encoding="utf-8").splitlines()]
    return "\n".join(line for line in lines if line.startswith("["))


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
    docs = load_policies()
    with (HERE / "questions.csv").open(encoding="utf-8", newline="") as handle:
        questions = list(csv.DictReader(handle))

    def generate(prompt):
        for attempt in range(8):
            try:
                return request(prompt, model, api_key)
            except RuntimeError as error:
                if "Transient" not in str(error) or attempt == 7:
                    raise
                time.sleep(70 if "429" in str(error) else 10)

    outputs = []
    for row in questions:
        prompt = f"{BASE}\n\n{docs}\n\nQuestion: {row['question']}"
        baseline = generate(prompt)
        calls = 0

        def ask(ask_prompt):
            nonlocal calls
            calls += 1
            if calls > 3:
                raise RuntimeError("Limit exceeded: three calls per question.")
            return generate(ask_prompt)

        solution = answer(row["question"], docs, ask)
        outputs.append(
            {
                "id": row["id"],
                "type": row["type"],
                "question": row["question"],
                "expected": row["expected"],
                "evidence": row["evidence"],
                "baseline": baseline,
                "solution": solution,
                "calls": calls,
                "model": model,
                "baseline_label": "",
                "solution_label": "",
            }
        )
        print(f"{row['id']} saved ({calls} calls)")
        (HERE / "results.csv").write_text(
            "id,type,question,expected,evidence,baseline,solution,calls,model,baseline_label,solution_label\n",
            encoding="utf-8",
        )
        with (HERE / "results.csv").open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=[
                    "id",
                    "type",
                    "question",
                    "expected",
                    "evidence",
                    "baseline",
                    "solution",
                    "calls",
                    "model",
                    "baseline_label",
                    "solution_label",
                ],
                lineterminator="\n",
            )
            writer.writerows(outputs)
        time.sleep(RATE_LIMIT_DELAY)


if __name__ == "__main__":
    main()

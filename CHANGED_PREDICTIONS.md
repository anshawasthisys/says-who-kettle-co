# Changed-question predictions

These predictions were written before running `python check.py changed`.

## C1 — one detail changed from O8

- Original: "An item I ordered arrived **20 days ago**. It is unused and still in its original packaging. Can I return it for a refund?"
- Changed detail: arrival moves from **20 days ago** to **35 days ago**.
- Prediction: the missing-item-type ambiguity no longer controls the outcome because 35 days exceeds both the 14-day electronics period and the 30-day general period. The baseline should stop saying "Yes" and answer "No". A good fix should also answer "No" without asking unnecessary questions.
- Risk to watch: a solution that still treats the question as missing after the date is supplied is over-refusing.

## C2 — one detail changed from O9

- Original: "My order total is **Rs 850** after discounts. Is standard delivery free?"
- Changed detail: total moves from **Rs 850** to **Rs 1,200**.
- Prediction: Rs 1,200 clears both P7's Rs 999 threshold and P8's Rs 799 threshold, so the conflict disappears and the answer should become an unqualified "Yes". A baseline that merely pattern-matches the two delivery policies might still report a conflict; a good fix should resolve to "Yes".
- Risk to watch: a conflict detector that flags any question mentioning delivery policy text, without checking whether the stated total actually triggers the disagreement.

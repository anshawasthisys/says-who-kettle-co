# Says Who? — Kettle & Co. Policy Assistant

End‑to‑end evaluation of a grounded LLM chatbot against a fixed policy document.

## Quick links
- **Full report** → [REPORT.md](REPORT.md)  
  (model history, investigated failures, fix description, scores, limitations, AI‑assistance disclosure, bonus results)
- **Demo checklist** → end of `REPORT.md` (exact commands to record the 2‑minute video)
- **Public repo** → https://github.com/anshawasthisys/says-who-kettle-co

## Key results
| Set | Baseline correct | Baseline unsupported | Solution correct | Solution unsupported |
|-----|------------------|----------------------|------------------|----------------------|
| Original (10) | 8 | 2 | 9 | 1 |
| Unseen (3)    | 2 | 1 | 3 | 0 |
| **Total**     | **10** | **3** | **12** | **1** |

The fix converts the two conflict‑related unsupported baselines (O9, O10) to correct and adds appropriate clarifications on missing‑info questions.

## Reproduce
```bash
# Baseline, repeat, changed (already committed under results/)
# Final comparison (already labelled)
GEMINI_MODEL=gemini-3.5-flash-lite python3 check.py original
GEMINI_MODEL=gemini-3.5-flash-lite python3 check.py unseen
# Score
GEMINI_MODEL=gemini-3.5-flash-lite python3 check.py score
```

## Bonuses
- **Second policy set** – `bonus/second_policy/results.csv`
- **Ablation (verifier disabled)** – `bonus/ablation_results.csv`
- **Before/after chart** – `results/before_after.png`
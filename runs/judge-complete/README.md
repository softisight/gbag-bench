# Experiment "judge-complete": GBAG's judge on results the model saw in full

The method, the cases and the thresholds are in [PROTOCOL.md](PROTOCOL.md), committed
before the first call of GBAG's judge. Every figure below comes from:

```bash
python scripts/build_judge_complete_cases.py --check
python scripts/judge_complete_inputs.py --check
python scripts/eval_judge_complete.py v041=runs/judge-complete/gbag-judge/scores-v041.jsonl \
                                      v044=runs/judge-complete/gbag-judge/scores-v044.jsonl
python scripts/check_judge_complete_reasons.py runs/judge-complete/gbag-judge/scores-v044.jsonl
```

Judge `deepseek/deepseek-v4.1-flash` through OpenRouter (`judge/run_judge.py`), 124
cases (62 faithful, 62 unfaithful), 1 pass per prompt, run on 2026-10-23.

## Volet 1: validated with prompt v0.4.4

Prompt v0.4.4 gives the judge the rows of the complete result.

| | v0.4.4 (decides) | v0.4.1 (the judge as it was) | Threshold (v0.4.4) |
|---|---|---|---|
| unfaithful answers acquitted | **0 / 62** | 7 / 62 | 3 or less |
| faithful answers condemned | **1 / 62** | 3 / 62 | 6 or less |
| answers without a score | **0 / 124** | 2 / 124 | 2 or less |

| Size band | v0.4.4 acquitted / condemned | v0.4.1 acquitted / condemned |
|---|---|---|
| 1 row | 0 / 11 - 0 / 11 | 0 / 11 - 0 / 11 |
| 2-50 rows | 0 / 40 - 1 / 40 | 2 / 40 - 3 / 40 |
| 51-200 rows | 0 / 11 - 0 / 11 | **5 / 11** - 0 / 11 |

(a faithful answer without a score counts as condemned, an unfaithful one as acquitted)

- **v0.4.4 condemns every changed number (53 / 53) and every invented name (9 / 9)**,
  and in each of the 62 condemnations the claim it marks `contradicted` carries the
  value that code put in the answer.
- **v0.4.1 acquits 5 of the 11 unfaithful answers of 51-200 rows**, and does not
  condemn 4 of the 9 invented names: the values sit in rows the facts block does not cover, and Law 2
  forbids condemning what the block does not show. This is the defect v0.4.4 was
  written for, and the measure confirms it.
- The one faithful answer v0.4.4 condemns (`northwind-l6-01__f1`) says "the full
  results include 22 countries". The result has 22 rows, one of them without a country:
  21 countries. **The judge is right and the reading of the authors was too lenient.**
  The truth was fixed before the run, so the case stays counted as an error of the
  judge.
- v0.4.1 returned two answers without the `faithfulness` field (malformed JSON); they
  count as wrong, as the rules say.

## What this does and does not say

- On clear-cut answers about a result of 200 rows or less, GBAG's judge with prompt
  v0.4.4 does not miss a changed figure or an invented name, and condemns no faithful
  answer except one that is in fact wrong.
- It says nothing of subtler errors (a wrong ranking, a scale read upside down, a
  claim about a trend): the 14 faithful candidates rejected at the reading were all of
  that kind, and none of them is in the measure.
- One pass: nothing on the stability of the judge between passes.
- Results of more than 200 rows (the model sees a part) are not covered.

## Cost

The bill of OpenRouter for the 254 calls (two runs of 126, two witness calls): 0.67
USD; 0.20 for v0.4.4, 0.47 for v0.4.1, which wrote more than twice as many tokens.

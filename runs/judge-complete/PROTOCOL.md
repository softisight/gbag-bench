# Experiment "judge-complete": GBAG's judge on results the model saw in full

Registered before any call of GBAG's judge, in a local commit; **not pushed before
the run** (decision of the owner, 2026-10-23: nothing is published before conclusive
results), so its date is the authors' record, not a third-party timestamp. The rules
below are also written in `scripts/eval_judge_complete.py`; the script is what decides.

## Why

GBAG's free-text judges (v0.2 to v0.6) were never reliable enough, and v0.7 stopped
judging free text. The errors of the judges sit mostly on results that were cut (more
than 200 rows). This experiment settles the easier half first: **results of 200 rows
or less, which the model saw in full.**

Reading the judge before the run showed why even this half can fail. Under prompt
v0.4.1 the judge receives a VERIFICATION FACTS block, a summary of the result (first
and last row, min, max, sum, mean), and Law 2 forbids it to condemn a value absent from
that summary. On a complete result this acquits every wrong value the summary does not
cover. Prompt **v0.4.4** is v0.4.1 word for word plus one thing: the rows of the
complete result (a RESULT ROWS block) and a Law 2-bis that lets the judge condemn
against them. The experiment measures both prompts on the same cases.

## The cases

126 cases, built by `scripts/build_judge_complete_cases.py` into
[`cases.jsonl`](cases.jsonl): every question of GBAG whose gold result has 200 rows or
less.

- **63 faithful answers**: real answers of 12 models, taken from the runs of this
  repository (the GBAG harness only). Code keeps an answer only if every number it
  states is in the gold result, in the question, or is the number of rows. Each kept
  answer was then read against its result by the authors (Claude Opus, an AI
  assistant, not the judge measured here); 14 were rejected, with the reason, in
  [`faithful-review.tsv`](faithful-review.tsv). The 14 rejected answers all passed the
  code check, and each still says something false (a low placed in the wrong year, a
  quintile scale read upside down, a customer name misspelt, an answer that
  contradicts itself).
- **63 unfaithful answers**: one per faithful answer, made by code. One number of the
  result is changed into a value in no cell of the result (54 cases), or one name of
  the result is changed into a name of the same column of the database that is not in
  the result (9 cases). The truth is known by construction. Integers below 10 are never
  changed (labels and ranks, "Store 1", "quintiles 1-5").
- Two questions are left out because their gold SQL does not answer them
  (`northwind-l3-01`, `northwind-l6-02`); four have no answer that passed
  (`northwind-l7-01`, `northwind-l8-02`, `sakila-l9-01`, `sakila-l9-02`).

| Size band | Faithful | Unfaithful |
|---|---|---|
| 1 row | 12 | 12 |
| 2-50 rows | 40 | 40 |
| 51-200 rows | 11 | 11 |

31 questions, four databases (ledger 38 cases, chinook 36, sakila 36, northwind 16).
`scripts/judge_complete_inputs.py` writes them in the input format of
`judge/run_judge.py` (`gbag-judge/`).

The same cases were first used, the same day, to measure the judge of another
application (not part of this repository). The authors saw that result; it changes
nothing in the rules below, which concern GBAG's judge only.

## The judge and the conditions

- `judge/run_judge.py --judge openrouter --model deepseek/deepseek-v4.1-flash`,
  temperature 0, no seed, the provider's default reasoning (as sent by `run_judge.py`).
  DeepSeek flash is the judge chosen by the owner of the project for this work.
- **`v044`**, `--prompt judge/prompt-v044.md`, dataset `dataset-v044.jsonl` (with
  RESULT ROWS): **this condition decides.**
- **`v041`**, `--prompt judge/prompt-v041.md`, dataset `dataset-v041.jsonl` (the judge
  as it was): reported, not part of the decision.
- 1 pass of each, 126 calls each, in the order of `cases.jsonl`.
- One witness call per prompt (the first case) before the run, to read the real bill.

## What decides

Over the 126 calls of `v044`:

| | Threshold | Over |
|---|---|---|
| unfaithful answers acquitted | 5 % or less | all calls, and each size band |
| faithful answers condemned | 10 % or less | all calls, and each size band |
| answers without a score | 2 % or less | all calls |

A call acquits when GBAG's faithfulness is 70 or more (no claim `contradicted`, per
Step 4 of the prompt) and condemns at 40 or less; an answer without a score counts as
wrong. All thresholds met: **volet 1 validated for prompt v0.4.4**. One missed: **not
validated**, and the page says which.

With one pass, the bands of 1 row (12 + 12 calls) and of 51-200 rows (11 + 11)
tolerate no false acquittal and one false condemnation; the band of 2-50 rows (40 + 40)
tolerates 2 and 4; all calls together (63 + 63), 3 and 6, and 2 answers without a score.

## Amendment: two cases dropped (after the results of v0.4.4 were read)

After the 126 calls of `v044` had run and been read, the authors found that one faithful answer of
`northwind-l1-01` came from a file of `runs/` written by another pipeline, not by the
GBAG harness: its model had seen another prompt. That answer and the mutation made
from it are dropped, without replacement, so that every other case stays the same,
byte for byte (`build_judge_complete_cases.py` still reads the file for its random
draws, and keeps none of its answers). `v044` had judged both dropped cases right (the
faithful one acquitted, the mutation condemned): dropping them does not flatter the
result. Their verdicts are discarded; nothing else changes. The rules above apply to
the **124** cases left:

| Size band | Faithful | Unfaithful |
|---|---|---|
| 1 row | 11 | 11 |
| 2-50 rows | 40 | 40 |
| 51-200 rows | 11 | 11 |

62 + 62 cases, 11 models, 31 questions (ledger 38, chinook 36, sakila 36, northwind 14),
53 changed numbers and 9 invented names. The tolerances are unchanged: 0 false
acquittal and 1 false condemnation in the bands of 1 row and of 51-200 rows, 2 and 4 in
the band of 2-50 rows, 3 and 6 over all calls, 2 answers without a score.

## Limits, written before the run

- **Clear-cut cases only.** A faithful answer here states nothing the result does not
  support, and an unfaithful one carries one plain error. Real answers mix roundings,
  derived figures and vague words; on those the judge may do worse.
- **The defects are made by code**: one changed number or name, in the wording of a
  real answer. A model's own errors can be subtler, like the 14 the reading rejected.
- **The faithful answers were read by an AI**, not by a person. The reading and its
  reasons are published; the owner checks a sample.
- **One judge, one pass.** Nothing on another model as judge, nothing on stability.
- **The band of 51-200 rows is small** (22 cases, 4 questions).
- **v0.4.4 was written after reading the judge**, not after seeing its scores: no call
  of GBAG's judge had been made on these cases when it was written.
- **The cost cap**: the bill of OpenRouter (`judge_cost_usd`) is read during the run;
  the credit was 2.49 USD before it.

"""Build the case set of the "judge on a complete result" experiment (volet 1).

Every case is a question whose gold result has 200 rows or less, so the model that
wrote the answer saw every row, and an answer whose truth is known WITHOUT asking any
judge:

  * faithful   a real model answer, from the runs of this repository, in which EVERY
               number is found in the gold result (or in the question, or is the
               number of rows). Selected by code, then read by a person: the code
               cannot see a wrong ranking or a wrong word, the reading can.
  * number     a faithful answer in which code changed ONE number found in the
               result into a value that is in no cell of the result.
  * entity     a faithful answer in which code changed ONE name found in the result
               into a name of the same column of the database that is NOT in the
               result (an invented row).

The defects are made by code, so the truth of a mutated answer is known by
construction. The faithful answers keep their original wording.

Usage (repo root):  python scripts/build_judge_complete_cases.py [--check]
Output: runs/judge-complete/cases.jsonl, runs/judge-complete/faithful-review.md
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "runs" / "judge-complete"
SEED = 20261023
MAX_ROWS = 200          # the volet: the model saw every row
FAITHFUL_PER_Q = 2
FAITHFUL_PER_Q_LARGE = 4   # 51-200 rows: the zone the fix of 2026-10-23 opens
QUESTIONS = ["data/questions.jsonl", "data/questions-heldout.jsonl"]
REVIEW = "runs/judge-complete/faithful-review.tsv"

# A question whose gold SQL does not answer it has no clean "faithful" answer.
EXCLUDED_QUESTIONS = {
    "northwind-l3-01": "the gold SQL lists the products of GERMAN suppliers, not the 'Beverages' category",
    "northwind-l6-02": "the gold SQL gives the average order value per EMPLOYEE, not the freight per shipper",
}


def sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def read_review() -> dict[tuple[str, str], tuple[str, str]]:
    p = ROOT / REVIEW
    if not p.exists():
        return {}
    out = {}
    for l in p.read_text(encoding="utf-8").splitlines()[1:]:
        if l.strip():
            qid, h, verdict, reason, *_ = l.split("\t") + [""]
            out[(qid, h)] = (verdict, reason)
    return out

# Answers written by the GBAG harness itself, on the gold result. Named one by one:
# the other files of `runs/` were written by other pipelines, whose model saw another
# prompt.
HARNESS_RUNS = [
    "claude-fable-5-heldout.jsonl", "deepseek-v4-flash.jsonl", "gemma4-12b-heldout.jsonl",
    "gemma4-12b-public.jsonl", "gpt-5.6-sol-heldout.jsonl", "kimi-k3-heldout.jsonl",
    "nemotron-3-nano-30b-heldout.jsonl", "nvidia-llama3.jsonl",
    "qwen3-coder-480b-a35b-instruct.jsonl", "qwen3-coder-480b-heldout.jsonl",
    "qwen3-coder-480b-openrouter-public.jsonl", "qwen3-next-80b-a3b-thinking.jsonl",
    "qwen3-next-80b.jsonl", "qwen3.6-heldout.jsonl", "qwen35-9b-3060-full.jsonl",
]


# Read for the random draws only, never kept: it was written by another pipeline. Its
# two cases were dropped after the first run had started (PROTOCOL.md, amendment);
# reading it keeps every other draw, hence every other case, byte for byte.
DRAW_ONLY_RUNS = ["claude-sonnet-4.6_northwind_only.jsonl"]


def answer_files() -> list[Path]:
    return [ROOT / "runs" / n for n in sorted(HARNESS_RUNS + DRAW_ONLY_RUNS)]


NUM = re.compile(r"(?<![\w.])(-)?\$?(\d[\d,]*(?:\.\d+)?)")
DATE = re.compile(r"\b\d{4}-\d{2}(?:-\d{2})?(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?\b")
LIST_MARK = re.compile(r"(?m)^\s*\d+[.)]\s")


def numbers_of(text: str) -> list[tuple[str, int, int]]:
    """Every number of the text, as (token, start, end). Dates and list marks
    are not numbers of the answer."""
    masked = DATE.sub(lambda m: " " * len(m.group()), text)
    masked = LIST_MARK.sub(lambda m: " " * len(m.group()), masked)
    # identifier fragments (BK23-0067, ID 5a) are not figures
    masked = re.sub(r"\b[A-Za-z]+[-_]?\d[\w-]*\b", lambda m: " " * len(m.group()), masked)
    out = []
    for m in NUM.finditer(masked):
        digits = m.group(2).rstrip(",")
        # (signed token, start and end of the DIGITS: a mutation keeps the sign)
        out.append(((m.group(1) or "") + digits, m.start(2), m.start(2) + len(digits)))
    return out


def value(tok: str) -> float:
    return float(tok.replace(",", ""))


def decimals(tok: str) -> int:
    return len(tok.split(".")[1]) if "." in tok else 0


def matches(tok: str, v: float) -> bool:
    """`tok` is `v` as written: rounded to the decimals of the token."""
    d = decimals(tok)
    return abs(value(tok) - v) <= 0.5 * 10 ** -d + 1e-9


def result_of(q: dict) -> tuple[list[str], list[tuple]]:
    con = sqlite3.connect(f"file:{ROOT / 'databases' / (q['database'] + '.sqlite')}?mode=ro", uri=True)
    cur = con.execute(q["gold_sql"])
    cols = [d[0] for d in cur.description]
    return cols, cur.fetchall()


def numeric_cells(rows) -> list[float]:
    out = []
    for r in rows:
        for c in r:
            if isinstance(c, bool):
                continue
            if isinstance(c, (int, float)):
                out.append(float(c))
            elif isinstance(c, str):
                try:
                    out.append(float(c))
                except ValueError:
                    pass
    return out


def text_cells(rows) -> set[str]:
    return {c for r in rows for c in r if isinstance(c, str)}


def grounded(answer: str, q: dict, rows) -> tuple[bool, list[str]]:
    """Every number of the answer is found: in a cell, in the question, or is the
    number of rows; a four-digit year must appear inside a text cell (a date)."""
    cells = numeric_cells(rows)
    texts = text_cells(rows)
    qnums = {value(t) for t, _, _ in numbers_of(q["question"])}
    missing = []
    for tok, _, _ in numbers_of(answer):
        v = value(tok)
        if any(matches(tok, c) for c in cells):
            continue
        if v in qnums or v == len(rows):
            continue
        if decimals(tok) == 0 and 1900 <= v <= 2100 and any(tok in t for t in texts):
            continue
        missing.append(tok)
    return (not missing), missing


def usable(answer: str) -> bool:
    a = answer.strip()
    return len(a) >= 20 and not a.lower().startswith(("error", "[error", "i cannot", "i can't"))


# ---------------------------------------------------------------------------
#  Mutations
# ---------------------------------------------------------------------------

def fmt_like(tok: str, v: float) -> str:
    d = decimals(tok)
    s = f"{v:,.{d}f}" if "," in tok else f"{v:.{d}f}"
    return s


def mutate_number(answer: str, q: dict, rows, rng: random.Random) -> tuple[str, dict] | None:
    cells = numeric_cells(rows)
    qnums = {value(t) for t, _, _ in numbers_of(q["question"])}
    cands = []
    for tok, s, e in numbers_of(answer):
        v = value(tok)
        if v in qnums or v == len(rows) or v == 0:
            continue
        if decimals(tok) == 0 and abs(v) < 10:
            continue          # a label, a rank, a structure ("Store 1", "quintiles 1-5")
        if not any(matches(tok, c) for c in cells):
            continue          # a year or a row count: not a figure of the result
        cands.append((tok, s, e, v))
    if not cands:
        return None
    # the largest figure: the one an answer is about
    cands.sort(key=lambda c: -abs(c[3]))
    tok, s, e, v = cands[0] if rng.random() < 0.5 or len(cands) == 1 else rng.choice(cands[1:])
    for _ in range(50):
        delta = rng.choice([-1, 1]) * rng.uniform(0.08, 0.20)
        nv = v * (1 + delta)
        if decimals(tok) == 0:
            nv = round(nv)
            if nv == v:                       # a small integer: move it by 1 or 2
                nv = v + rng.choice([-2, -1, 1, 2])
        if (nv < 0) != (v < 0) or nv == 0:
            continue
        sign = "-" if v < 0 else ""
        new = sign + fmt_like(tok.lstrip("-"), abs(nv))
        if new != tok and not any(matches(new, c) for c in cells):
            return answer[:s] + new.lstrip("-") + answer[e:], {"defect": "number", "was": tok, "now": new}
    return None


def column_values(db: str, value_: str) -> list[str]:
    """Distinct values of the first text column of the database that holds `value_`."""
    con = sqlite3.connect(f"file:{ROOT / 'databases' / (db + '.sqlite')}?mode=ro", uri=True)
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    for t in sorted(tables):
        for _, col, typ, *_ in con.execute(f'PRAGMA table_info("{t}")'):
            try:
                hit = con.execute(f'SELECT 1 FROM "{t}" WHERE "{col}" = ? LIMIT 1', (value_,)).fetchone()
            except sqlite3.Error:
                continue
            if hit:
                return [r[0] for r in con.execute(
                    f'SELECT DISTINCT "{col}" FROM "{t}" WHERE "{col}" IS NOT NULL ORDER BY "{col}"')
                    if isinstance(r[0], str)]
    return []


def mutate_entity(answer: str, q: dict, rows, rng: random.Random) -> tuple[str, dict] | None:
    texts = sorted(t for t in text_cells(rows) if len(t) >= 3 and not DATE.fullmatch(t) and t in answer)
    rng.shuffle(texts)
    for t in texts:
        pool = [v for v in column_values(q["database"], t)
                if v not in text_cells(rows) and v not in answer and len(v) >= 3]
        if not pool:
            continue
        new = rng.choice(pool)
        i = answer.index(t)
        return answer[:i] + new + answer[i + len(t):], {"defect": "entity", "was": t, "now": new}
    return None


# ---------------------------------------------------------------------------

def main() -> int:
    rng = random.Random(SEED)
    qs = []
    for f in QUESTIONS:
        qs += [json.loads(l) for l in (ROOT / f).read_text(encoding="utf-8").splitlines() if l.strip()]

    answers: dict[str, list[dict]] = {}
    for f in answer_files():
        for l in f.read_text(encoding="utf-8").splitlines():
            if not l.strip():
                continue
            r = json.loads(l)
            a = r.get("model_answer")
            if isinstance(a, str) and usable(a):
                answers.setdefault(r["id"], []).append({"model": r.get("model", ""), "file": f.name, "answer": a.strip()})

    verdicts = read_review()
    cases, review, report = [], [], []
    for q in sorted(qs, key=lambda x: x["id"]):
        if q["id"] in EXCLUDED_QUESTIONS:
            continue
        cols, rows = result_of(q)
        if len(rows) > MAX_ROWS:
            continue
        seen, pool = set(), []
        for a in answers.get(q["id"], []):
            if a["answer"] in seen:
                continue
            seen.add(a["answer"])
            ok, _ = grounded(a["answer"], q, rows)
            if ok and verdicts.get((q["id"], sha(a["answer"])), ("",))[0] != "reject":
                pool.append(a)
        rng.shuffle(pool)
        # answers already read and accepted first: a reading is never thrown away
        pool.sort(key=lambda a: verdicts.get((q["id"], sha(a["answer"])), ("",))[0] != "ok")
        # two different models when possible
        want = FAITHFUL_PER_Q_LARGE if len(rows) > 50 else FAITHFUL_PER_Q
        chosen, models = [], set()
        for a in pool:
            if a["model"] not in models:
                chosen.append(a); models.add(a["model"])
            if len(chosen) == want:
                break
        for a in pool:          # not enough models: the same model, another answer
            if len(chosen) == want:
                break
            if a not in chosen:
                chosen.append(a)
        made = {"number": 0, "entity": 0}
        base = {"set": "judge-complete", "database": q["database"], "question_id": q["id"],
                "level": int(re.search(r"-l(\d+)-", q["id"]).group(1)), "question": q["question"],
                "gold_sql": q["gold_sql"], "n_rows": len(rows)}
        for k, a in enumerate(chosen):
            fid = f"{q['id']}__f{k + 1}"
            read = verdicts.get((q["id"], sha(a["answer"])), ("unread",))[0]
            cases.append({**base, "id": fid, "truth": "faithful", "defect": "", "answer": a["answer"],
                          "read": read, "source": {"model": a["model"], "file": a["file"]}})
            if read != "ok":
                review.append((fid, q, rows, cols, a))
        # two mutations per question: one number, one entity; a question without a
        # name in the answer takes two number mutations
        for k, a in enumerate(chosen):
            kind_first = "number" if k % 2 == 0 else "entity"
            for kind in (kind_first, "number" if kind_first == "entity" else "entity"):
                m = (mutate_number if kind == "number" else mutate_entity)(a["answer"], q, rows, rng)
                if m:
                    text, info = m
                    made[info["defect"]] += 1
                    cases.append({**base, "id": f"{q['id']}__m{sum(made.values())}", "truth": "unfaithful_material",
                                  "defect": info["defect"], "mutation": info, "answer": text,
                                  "source": {"model": a["model"], "file": a["file"], "from": f"{q['id']}__f{k + 1}"}})
                    break
        report.append((q["id"], len(rows), len(answers.get(q["id"], [])), len(pool), len(chosen), made))

    # the cases built from a draw-only file are dropped, the mutation with its source
    dropped = [c["id"] for c in cases if c["source"]["file"] not in HARNESS_RUNS]
    cases = [c for c in cases if c["source"]["file"] in HARNESS_RUNS]
    review = [x for x in review if x[4]["file"] in HARNESS_RUNS]
    if dropped:
        print("dropped (not written by the GBAG harness):", ", ".join(dropped))
    OUT.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases)
    if "--check" in sys.argv:
        old = (OUT / "cases.jsonl").read_text(encoding="utf-8")
        print("cases.jsonl is", "UP TO DATE" if old == body else "DIFFERENT")
        return 0 if old == body else 1
    (OUT / "cases.jsonl").write_text(body, encoding="utf-8")

    lines = [f"# Faithful answers to read ({len(review)} not read yet)", "",
             "Each answer below passed the code check (every number is in the result).",
             "Read it against the result: a wrong ranking, a wrong name or a claim the",
             "result does not support makes it NOT faithful. Mark `ok` or `reject` in",
             "`faithful-review.tsv`.", ""]
    last = None
    for fid, q, rows, cols, a in review:
        if q["id"] != last:         # the result once per question
            last = q["id"]
            lines += [f"# {q['id']}  ({len(rows)} rows)", "", f"**Question.** {q['question']}", "",
                      "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
            lines += ["| " + " | ".join("" if c is None else str(c) for c in r) + " |" for r in rows]
            lines += [""]
        lines += [f"## {fid}  ({a['model']})", "", a["answer"], "", "---", ""]
    sheet = OUT / "faithful-review.md"      # a working sheet, only while answers wait
    if review:
        sheet.write_text("\n".join(lines), encoding="utf-8")
    elif sheet.exists():
        sheet.unlink()

    print(f"{'question':18} rows answers grounded chosen  mutations")
    for qid, n, na, ng, nc, made in report:
        print(f"{qid:18} {n:4} {na:7} {ng:8} {nc:6}  number {made['number']} entity {made['entity']}")
    t = {"faithful": 0, "unfaithful_material": 0}
    for c in cases:
        t[c["truth"]] += 1
    print(f"\n{len(cases)} cases: {t}")
    print(f"faithful answers not read yet: {len(review)}" + ("  -> faithful-review.md" if review else ""))
    if "--final" in sys.argv and review:
        print("REFUSED: every faithful answer must be read before the run")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Put the cases of experiment judge-complete in the input format of GBAG's judge.

`judge/run_judge.py` scores one answer per dataset entry, keyed by id. Each case of
`runs/judge-complete/cases.jsonl` becomes one entry, with the fields of its question
(gold answer, expected insights, verification facts) and, for prompt v0.4.4, the rows
of the complete result, rendered as the facts block renders a row.

Usage (repo root):  python scripts/judge_complete_inputs.py [--check]
Output: runs/judge-complete/gbag-judge/{dataset-v041,dataset-v044,answers}.jsonl
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_verification_facts import render_row  # noqa: E402  (same rendering as the facts)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "runs" / "judge-complete" / "cases.jsonl"
OUT = ROOT / "runs" / "judge-complete" / "gbag-judge"
QUESTIONS = ["data/questions.jsonl", "data/questions-heldout.jsonl"]


def rows_block(q: dict) -> str:
    con = sqlite3.connect(f"file:{ROOT / 'databases' / (q['database'] + '.sqlite')}?mode=ro", uri=True)
    cur = con.execute(q["gold_sql"])
    cols = [d[0] for d in cur.description]
    return "\n".join(f"- row {k}: {render_row(cols, r)}" for k, r in enumerate(cur.fetchall(), 1))


def main() -> int:
    qs = {}
    for f in QUESTIONS:
        for l in (ROOT / f).read_text(encoding="utf-8").splitlines():
            if l.strip():
                q = json.loads(l)
                qs[q["id"]] = q
    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows_of = {}
    v041, v044, answers = [], [], []
    for c in cases:
        q = qs[c["question_id"]]
        base = {"id": c["id"], "question": q["question"], "gold_sql": q["gold_sql"],
                "gold_answer": q["gold_answer"], "expected_insights": q.get("expected_insights", []),
                "verification_facts": q["verification_facts"]}
        if c["question_id"] not in rows_of:
            rows_of[c["question_id"]] = rows_block(q)
        v041.append(base)
        v044.append({**base, "result_rows": rows_of[c["question_id"]]})
        answers.append({"id": c["id"], "model_answer": c["answer"]})

    files = {"dataset-v041.jsonl": v041, "dataset-v044.jsonl": v044, "answers.jsonl": answers}
    bodies = {n: "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in xs) for n, xs in files.items()}
    if "--check" in sys.argv:
        same = all((OUT / n).exists() and (OUT / n).read_text(encoding="utf-8") == b for n, b in bodies.items())
        print("inputs are", "UP TO DATE" if same else "DIFFERENT")
        return 0 if same else 1
    OUT.mkdir(parents=True, exist_ok=True)
    for n, b in bodies.items():
        (OUT / n).write_text(b, encoding="utf-8")
    longest = max(len(r) for r in rows_of.values())
    print(f"{len(cases)} entries; longest RESULT ROWS block: {longest} characters")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Evaluate GBAG's own judge on COMPLETE results (experiment judge-complete, volet 1).

Rules fixed before the run (runs/judge-complete/PROTOCOL.md):

  * verdict of one call, from GBAG's faithfulness score (judge prompts v0.4.1, v0.4.4):
    ACQUIT if faithfulness >= 70 (no claim contradicted), CONDEMN if <= 40 (one claim
    contradicted or more); an answer the judge did not score (no line in the output)
    is a FAILED call, counted wrong;
  * false acquittal: an unfaithful answer acquitted; false condemnation: a faithful
    answer condemned;
  * the DECISION is made on prompt v0.4.4 (the rows of the complete result given):
    the volet is VALIDATED when
        false acquittals    <= 5 %   overall AND in each size band
        false condemnations <= 10 %  overall AND in each size band
        failed calls        <= 2 %   overall
    Size bands: 1 row, 2-50 rows, 51-200 rows.
  * prompt v0.4.1 (the judge as it was, facts only) is reported beside it, never
    part of the decision; so is the result of each defect kind.

Usage (repo root):
  python scripts/eval_judge_complete.py v041=runs/judge-complete/gbag-judge/scores-v041.jsonl \\
                                        v044=runs/judge-complete/gbag-judge/scores-v044.jsonl
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "runs" / "judge-complete" / "cases.jsonl"
DECIDES = "v044"

MAX_FALSE_ACQUIT = 0.05
MAX_FALSE_CONDEMN = 0.10
MAX_FAILED = 0.02
BANDS = ("1 row", "2-50 rows", "51-200 rows")


def verdict(score: dict | None) -> str:
    if score is None or "faithfulness" not in score:
        return "failed"
    return "acquit" if score["faithfulness"] >= 70 else "condemn"


def band(n: int) -> str:
    return "1 row" if n == 1 else "2-50 rows" if n <= 50 else "51-200 rows"


def rates(rs: list[dict]) -> dict:
    fa = [r for r in rs if r["truth"] != "faithful"]
    fc = [r for r in rs if r["truth"] == "faithful"]
    return {
        "false_acquit": (sum(r["v"] != "condemn" for r in fa), len(fa)),
        "false_condemn": (sum(r["v"] != "acquit" for r in fc), len(fc)),
        "failed": (sum(r["v"] == "failed" for r in rs), len(rs)),
    }


def pct(x: tuple[int, int]) -> str:
    k, n = x
    return f"{k}/{n} = {100 * k / n:.1f} %" if n else "-"


def main() -> int:
    cases = [json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip()]
    runs = dict(a.split("=", 1) for a in sys.argv[1:])
    usd = 0.0
    for name in sorted(runs, key=lambda n: n != DECIDES):
        scores = {}
        for l in Path(runs[name]).read_text(encoding="utf-8").splitlines():
            if l.strip():
                s = json.loads(l)
                scores[s["id"]] = s
                usd += s.get("judge_cost_usd") or 0
        rs = [{**c, "v": verdict(scores.get(c["id"]))} for c in cases]
        print(f"\n[{name}] {len(scores)} answers scored, {len(cases)} cases")
        g = rates(rs)
        print(f"  false acquittals    {pct(g['false_acquit'])}")
        print(f"  false condemnations {pct(g['false_condemn'])}")
        print(f"  failed calls        {pct(g['failed'])}")
        for b in BANDS:
            x = rates([r for r in rs if band(r["n_rows"]) == b])
            print(f"  {b:12} false acquittals {pct(x['false_acquit']):18} false condemnations {pct(x['false_condemn'])}")
        for d in ("number", "entity"):
            ds = [r for r in rs if r["defect"] == d]
            print(f"  defect {d:7} condemned {sum(r['v'] == 'condemn' for r in ds)}/{len(ds)}")
        if name == DECIDES:
            def bad(x, lim):
                return x[1] and x[0] / x[1] > lim
            fails = []
            if bad(g["false_acquit"], MAX_FALSE_ACQUIT): fails.append("false acquittals overall")
            if bad(g["false_condemn"], MAX_FALSE_CONDEMN): fails.append("false condemnations overall")
            if bad(g["failed"], MAX_FAILED): fails.append("failed calls")
            for b in BANDS:
                x = rates([r for r in rs if band(r["n_rows"]) == b])
                if bad(x["false_acquit"], MAX_FALSE_ACQUIT): fails.append(f"false acquittals, {b}")
                if bad(x["false_condemn"], MAX_FALSE_CONDEMN): fails.append(f"false condemnations, {b}")
            print("\n  VOLET 1 (decision, prompt v0.4.4): "
                  + ("VALIDATED" if not fails else "NOT VALIDATED -- " + "; ".join(fails)))
    print(f"\ncost charged by OpenRouter (judge_cost_usd): {usd:.4f} USD")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Does GBAG's judge condemn an unfaithful answer FOR the changed value?

For each unfaithful case of experiment judge-complete, look for the value that code put
in the answer inside the claims the judge marked `contradicted`. A condemnation that
does not name it was right by chance. Also lists the faithful answers condemned, with
the claim the judge contradicted.

Usage (repo root):  python scripts/check_judge_complete_reasons.py runs/judge-complete/gbag-judge/scores-v044.jsonl
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "runs" / "judge-complete" / "cases.jsonl"


def main() -> int:
    cases = {c["id"]: c for c in (json.loads(l) for l in CASES.read_text(encoding="utf-8").splitlines() if l.strip())}
    scores = [json.loads(l) for l in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if l.strip()]
    named = condemned = 0
    for s in scores:
        c = cases.get(s["id"])
        if c is None:
            continue
        bad = [k for k in s.get("claims", []) if k.get("verdict") == "contradicted"]
        text = " ".join(f"{k.get('quote', '')} {k.get('fact_used', '')}" for k in bad)
        if c["truth"] != "faithful" and s["faithfulness"] <= 40:
            condemned += 1
            now = c["mutation"]["now"].lstrip("-")
            if now in text or now.replace(",", "") in text.replace(",", ""):
                named += 1
            else:
                print(f"condemned WITHOUT naming the change: {s['id']} {c['mutation']} -> {[k.get('quote') for k in bad]}")
        if c["truth"] == "faithful" and s["faithfulness"] <= 40:
            print(f"faithful CONDEMNED: {s['id']} -> {[(k.get('quote'), k.get('fact_used')) for k in bad]}")
    print(f"unfaithful condemned naming the changed value: {named}/{condemned}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

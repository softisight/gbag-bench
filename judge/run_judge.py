"""
GBAG Judge — scores model answers against the gold reference.

Usage:
    python judge/run_judge.py \\
        --dataset data/questions.jsonl \\
        --answers path/to/model_answers.jsonl \\
        --output path/to/scores.jsonl \\
        --judge anthropic   # or: openai | nvidia | openrouter | deepseek

Input answers file (JSONL, one per line):
    {"id": "sakila-l1-01", "model_answer": "There are 200 actors..."}

Output (JSONL):
    {"id": "...", "gbag_score": 87.4, "faithfulness": 95, "completeness": 80,
     "insight": 70, "...justifications...",
     "judge_input_tokens": 512, "judge_output_tokens": 128, "judge_cost_usd": 0.002}

Requires: ANTHROPIC_API_KEY or OPENAI_API_KEY environment variable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

# pricing helpers (repo root)
sys.path.insert(0, str(Path(__file__).parent.parent))
from pricing import estimate_cost, format_cost


JUDGE_PROMPT_PATH = Path(__file__).parent / "prompt.md"
PROMPT_OVERRIDE: Path | None = None

# OpenRouter execution condition, set from the command line. None = not sent, which
# reproduces every hosted run made before v0.4: no seed, default routing, the provider's
# default reasoning. JUDGE_VALIDATION.md blamed hosted instability on "cannot pin the
# seed" while this caller had never sent one; PROTOCOL_v0.4.md tests that claim.
OR_SEED: int | None = None
OR_PROVIDER: str | None = None      # endpoint tag, e.g. "deepinfra/fp8"; pinned, no fallback
OR_REASONING: bool | None = None

# What actually served the last call. The requested provider is not proof: only the
# response says which endpoint ran the judge.
LAST_CALL: dict = {}


def load_judge_system_prompt() -> str:
    """Extract the System prompt section from prompt.md."""
    text = (PROMPT_OVERRIDE or JUDGE_PROMPT_PATH).read_text(encoding="utf-8")
    marker = "## System prompt"
    idx = text.find(marker)
    if idx == -1:
        raise RuntimeError("Could not locate '## System prompt' in judge/prompt.md")
    return text[idx + len(marker):].strip()


def build_user_message(question: dict, model_answer: str) -> str:
    msg = (
        f"QUESTION:\n{question['question']}\n\n"
        f"SQL:\n{question['gold_sql']}\n\n"
        f"GOLD ANSWER:\n{question['gold_answer']}\n\n"
        f"EXPECTED INSIGHTS:\n"
        + "\n".join(f"- {i}" for i in question.get("expected_insights", []))
    )
    # Deterministic facts computed from the database by
    # scripts/build_verification_facts.py. Present from judge prompt v0.3 onward.
    # Optional on purpose: datasets built before v0.3 still run unchanged.
    # Scope resolution computed by scripts/resolve_scope.py: r3 is non-local, so it is
    # settled once in code and handed to the judge as a local fact (prompt v0.4.2+).
    scope = question.get("scope_resolution")
    if scope:
        msg += "\n\n" + scope
    facts = question.get("verification_facts")
    if facts:
        msg += f"\n\nVERIFICATION FACTS (computed from the database, authoritative):\n{facts}"
    # The rows of a COMPLETE result (judge prompt v0.4.4+, experiment judge-complete):
    # the judge then sees every row the model saw. Optional: absent, the message is the
    # one of every earlier prompt, byte for byte.
    rows = question.get("result_rows")
    if rows:
        msg += f"\n\nRESULT ROWS (the complete result: exactly the rows the model received):\n{rows}"
    return msg + f"\n\nMODEL ANSWER:\n{model_answer}\n"


# ---------------------------------------------------------------------------
# Judge callers — return (text, input_tokens, output_tokens)
# ---------------------------------------------------------------------------

def call_anthropic(system: str, user: str, model: str = "claude-sonnet-4-6") -> tuple[str, int | None, int | None]:
    from anthropic import Anthropic
    client = Anthropic()
    resp = client.messages.create(
        model=model,
        max_tokens=1024,
        temperature=0,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return resp.content[0].text, resp.usage.input_tokens, resp.usage.output_tokens


def call_openai(system: str, user: str, model: str = "gpt-5") -> tuple[str, int | None, int | None]:
    from openai import OpenAI
    client = OpenAI()
    resp = client.chat.completions.create(
        model=model,
        temperature=0,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    usage = resp.usage
    return resp.choices[0].message.content, (usage.prompt_tokens if usage else None), (usage.completion_tokens if usage else None)


def call_nvidia(system: str, user: str, model: str = "nvidia/llama-3.3-nemotron-super-49b-v1") -> tuple[str, int | None, int | None]:
    """NVIDIA NIM API — OpenAI-compatible. Set NVIDIA_API_KEY."""
    from openai import OpenAI
    client = OpenAI(
        api_key=os.environ["NVIDIA_API_KEY"],
        base_url="https://integrate.api.nvidia.com/v1",
    )
    resp = client.chat.completions.create(
        model=model,
        temperature=0,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    usage = resp.usage
    return resp.choices[0].message.content, (usage.prompt_tokens if usage else None), (usage.completion_tokens if usage else None)


def call_openrouter(system: str, user: str, model: str = "anthropic/claude-sonnet-4-5") -> tuple[str, int | None, int | None]:
    """OpenRouter API. Set OPENROUTER_API_KEY.

    Plain HTTP rather than the OpenAI SDK: the fields that make a hosted run
    reproducible (the endpoint that served it, the cost OpenRouter charged, the
    reasoning tokens) live outside the OpenAI schema.
    """
    import requests

    body: dict = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "usage": {"include": True},
    }
    if OR_SEED is not None:
        body["seed"] = OR_SEED
    if OR_PROVIDER is not None:
        body["provider"] = {"order": [OR_PROVIDER], "allow_fallbacks": False}
    if OR_REASONING is not None:
        body["reasoning"] = {"enabled": OR_REASONING}

    resp = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"},
        json=body,
        timeout=900,
    )
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"OpenRouter: {data['error'].get('message', data['error'])}")

    usage = data.get("usage") or {}
    LAST_CALL.clear()
    LAST_CALL.update({
        "provider": data.get("provider"),
        "model": data.get("model"),
        "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "cost_usd": usage.get("cost"),
    })
    msg = data["choices"][0]["message"]
    return msg.get("content") or "", usage.get("prompt_tokens"), usage.get("completion_tokens")


def openrouter_quantizations(model: str) -> dict[str, str]:
    """provider name -> quantization, as OpenRouter lists it for this model's endpoints.

    The chat response names the provider but not the precision it served. The listing
    is the only public source, so it is recorded as "listed", not as measured.
    """
    import requests
    r = requests.get(f"https://openrouter.ai/api/v1/models/{model}/endpoints", timeout=30)
    r.raise_for_status()
    return {e["provider_name"]: e.get("quantization") for e in r.json()["data"]["endpoints"]}


def ollama_model_info(model: str) -> dict:
    """Server version, quantization and digest of the local judge, read from the host."""
    import requests
    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    if not host.startswith("http"):
        host = "http://" + host
    info: dict = {"ollama_version": requests.get(f"{host}/api/version", timeout=30).json().get("version")}
    for m in requests.get(f"{host}/api/tags", timeout=30).json().get("models", []):
        if m["name"] == model:
            info.update({"quantization": m["details"].get("quantization_level"),
                         "digest": m.get("digest", "")[:16]})
    return info


def call_ollama(system: str, user: str, model: str = "phi4:14b") -> tuple[str, int | None, int | None]:
    """Local Ollama judge. Set OLLAMA_HOST to target another machine.

    Three settings are not optional here, they are the experiment:

      num_ctx     the longest prompt in the held-out suite measures ~5,000 tokens and
                  the per-claim verification table adds output on top. A context
                  smaller than the prompt makes Ollama truncate FROM THE START, i.e.
                  exactly where the gold facts live: the judge then scores without
                  them and produces textbook gold_starvation that looks like model
                  weakness. Override with GBAG_OLLAMA_NUM_CTX if needed.
      temperature 0, so that the self-consistency floor (same judge, same answer,
                  three passes) measures the runtime and not the sampler.
      format      strict JSON, because small models drift out of the schema far more
                  than hosted ones do.
    """
    import requests

    host = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
    if not host.startswith("http"):
        host = "http://" + host
    num_ctx = int(os.environ.get("GBAG_OLLAMA_NUM_CTX", "16384"))
    payload = {
        "model": model,
        "system": system,
        "prompt": user,
        "stream": False,
        "format": "json",
        "think": False,
        "options": {"temperature": 0, "num_ctx": num_ctx, "seed": 42},
    }
    resp = requests.post(f"{host}/api/generate", json=payload, timeout=900)
    resp.raise_for_status()
    data = resp.json()

    prompt_tok = data.get("prompt_eval_count")
    if prompt_tok and prompt_tok >= num_ctx:
        raise RuntimeError(
            f"prompt used {prompt_tok} tokens against num_ctx={num_ctx}: the context was "
            "saturated and the head of the prompt was silently dropped. Raise "
            "GBAG_OLLAMA_NUM_CTX before trusting any score from this run."
        )
    return data.get("response", ""), prompt_tok, data.get("eval_count")


def call_deepseek(system: str, user: str, model: str = "deepseek-chat") -> tuple[str, int | None, int | None]:
    """DeepSeek API is OpenAI-compatible. Set DEEPSEEK_API_KEY."""
    from openai import OpenAI
    client = OpenAI(
        api_key=os.environ["DEEPSEEK_API_KEY"],
        base_url="https://api.deepseek.com",
    )
    resp = client.chat.completions.create(
        model=model,
        temperature=0,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    usage = resp.usage
    return resp.choices[0].message.content, (usage.prompt_tokens if usage else None), (usage.completion_tokens if usage else None)


def parse_judge_response(raw: str) -> dict:
    """Extract JSON object from the judge's response (tolerant of fences)."""
    if not raw:
        raise ValueError("judge returned empty response (content filter or rate limit?)")
    s = raw.strip()
    if s.startswith("```"):
        s = s.split("```", 2)[1]
        if s.startswith("json"):
            s = s[4:]
        s = s.strip()
        if s.endswith("```"):
            s = s[:-3].strip()
    return json.loads(s)


def _clamp(v) -> int:
    """Clamp a judge score to [0, 100]. Some judges (e.g. DeepSeek v3.2) return
    -1 to mean 'cannot evaluate' — treat that as 0 so it doesn't pollute the
    averages or the JSONL output."""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, n))


def clamp_scores(scores: dict) -> dict:
    """Return a copy of the parsed judge response with F/C/I clamped to 0-100."""
    out = dict(scores)
    for k in ("faithfulness", "completeness", "insight"):
        if k in out:
            out[k] = _clamp(out[k])
    return out


def compute_gbag_score(scores: dict) -> float:
    f = _clamp(scores["faithfulness"])
    c = _clamp(scores["completeness"])
    i = _clamp(scores["insight"])
    return round(0.50 * f + 0.30 * c + 0.20 * i, 2)


def _fmt_tokens(n: int | None) -> str:
    return f"{n:,}" if n is not None else "n/a"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dataset", required=True, help="Path to questions.jsonl")
    ap.add_argument("--answers", required=True, help="Path to model_answers.jsonl")
    ap.add_argument("--output", required=True, help="Where to write scores.jsonl")
    ap.add_argument("--judge", choices=["anthropic", "openai", "nvidia", "openrouter", "deepseek", "ollama"], default="anthropic")
    ap.add_argument("--model", default=None, help="Override judge model id")
    ap.add_argument("--limit", type=int, default=0, help="Score only first N (debug)")
    ap.add_argument("--prompt", default=None, help="alternative judge prompt file")
    ap.add_argument("--resume", action="store_true",
                    help="Skip questions already scored in the output file (retry errors only)")
    ap.add_argument("--seed", type=int, default=None,
                    help="openrouter: send this seed (default: none sent)")
    ap.add_argument("--provider", default=None,
                    help="openrouter: pin this endpoint tag, no fallback (e.g. deepinfra/fp8)")
    ap.add_argument("--reasoning", choices=["on", "off"], default=None,
                    help="openrouter: force reasoning on or off (default: provider's default)")
    ap.add_argument("--max-usd", type=float, default=0,
                    help="stop as soon as the cost charged so far reaches this amount (0: no cap)")
    args = ap.parse_args()
    global PROMPT_OVERRIDE, OR_SEED, OR_PROVIDER, OR_REASONING
    if getattr(args, "prompt", None):
        PROMPT_OVERRIDE = Path(args.prompt)
    if args.judge != "openrouter" and (args.seed is not None or args.provider or args.reasoning):
        ap.error("--seed, --provider and --reasoning apply to --judge openrouter only")
    OR_SEED = args.seed
    OR_PROVIDER = args.provider
    OR_REASONING = None if args.reasoning is None else args.reasoning == "on"

    dataset = {q["id"]: q for q in (json.loads(l) for l in Path(args.dataset).open(encoding="utf-8") if l.strip())}
    answers = [json.loads(l) for l in Path(args.answers).open(encoding="utf-8") if l.strip()]
    if args.limit:
        answers = answers[: args.limit]

    system = load_judge_system_prompt()
    caller = {"anthropic": call_anthropic, "openai": call_openai, "nvidia": call_nvidia, "openrouter": call_openrouter, "deepseek": call_deepseek, "ollama": call_ollama}[args.judge]
    kwargs = {"model": args.model} if args.model else {}
    judge_model = args.model or {"anthropic": "claude-sonnet-4-6", "openai": "gpt-5", "nvidia": "nvidia/llama-3.3-nemotron-super-49b-v1", "openrouter": "anthropic/claude-sonnet-4-5", "deepseek": "deepseek-chat", "ollama": "phi4:14b"}[args.judge]

    # Stamped on EVERY scored line, because a run that cannot be re-labelled cannot be
    # re-checked. On 2026-08-06 the same case (claude-fable-5 / ledger-l10-02) carried 40
    # in calibration and 100 in the 105-judgment pass. Deciding whether that was a prompt
    # change, a dataset change, a host change or plain run-to-run drift was impossible
    # from the artefacts: they recorded the scores and the token counts and nothing else.
    # It cost a judge re-run to answer a question the files should have answered. The
    # environment variables are the trap in particular — OLLAMA_HOST and
    # GBAG_OLLAMA_NUM_CTX steer the result and leave no trace of having done so.
    #
    # The prompt is fingerprinted on the string actually sent, not on the path: a file
    # edited between two runs keeps its name.
    judge_config: dict = {
        "backend": args.judge,
        "model": judge_model,
        "prompt_file": str(PROMPT_OVERRIDE or JUDGE_PROMPT_PATH),
        "prompt_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest()[:16],
        "dataset": args.dataset,
        "answers": args.answers,
    }
    if args.judge == "ollama":
        judge_config.update({
            "host": os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
            "num_ctx": int(os.environ.get("GBAG_OLLAMA_NUM_CTX", "16384")),
            "seed": 42,
            "temperature": 0,
            "think": False,
            **ollama_model_info(judge_model),
        })
    else:
        # Hosted backends record what they were asked to do, including what they were
        # NOT asked: a null seed is a condition, not a missing field.
        judge_config.update({
            "seed": OR_SEED if args.judge == "openrouter" else None,
            "provider_requested": OR_PROVIDER if args.judge == "openrouter" else None,
            "reasoning": args.reasoning if args.judge == "openrouter" else None,
            "temperature": 0,
        })
    quantizations = openrouter_quantizations(judge_model) if args.judge == "openrouter" else {}

    # --resume: load already-scored IDs from existing output file
    done_ids: set[str] = set()
    out_path = Path(args.output)
    if args.resume and out_path.exists():
        for line in out_path.open(encoding="utf-8"):
            if line.strip():
                done_ids.add(json.loads(line)["id"])
        print(f"Resume: {len(done_ids)} already scored, {len(answers) - len(done_ids)} remaining.")

    out = out_path.open("a" if args.resume else "w", encoding="utf-8")

    n_ok = n_err = 0
    total_in: int = 0
    total_out: int = 0
    total_cost: float = 0.0
    tokens_known = False

    for i, ans in enumerate(answers, 1):
        qid = ans["id"]
        if qid in done_ids:
            print(f"[{i}/{len(answers)}] {qid}: skipped (already done)")
            continue
        if args.max_usd and total_cost >= args.max_usd:
            print(f"cost cap reached: {total_cost:.4f} USD of {args.max_usd:.2f} -- stopped before {qid}")
            break
        q = dataset.get(qid)
        if not q:
            print(f"[{i}/{len(answers)}] {qid}: NOT IN DATASET — skipped", file=sys.stderr)
            continue
        user = build_user_message(q, ans["model_answer"])
        try:
            LAST_CALL.clear()
            raw, in_tok, out_tok = caller(system, user, **kwargs)
            parsed = clamp_scores(parse_judge_response(raw))
            score = compute_gbag_score(parsed)

            served = None
            if args.judge == "openrouter":
                served = {**LAST_CALL, "quantization_listed": quantizations.get(LAST_CALL.get("provider"))}
                norm = lambda s: "".join(ch for ch in s.lower() if ch.isalnum())
                if OR_PROVIDER and served["provider"] and \
                        norm(served["provider"]) != norm(OR_PROVIDER.split("/")[0]):
                    # allow_fallbacks=false should make this impossible; if it ever
                    # happens, the score belongs to another condition and must not land
                    # in this file.
                    raise RuntimeError(f"pinned {OR_PROVIDER} but served by {served['provider']}")

            cost = None
            if in_tok is not None and out_tok is not None:
                tokens_known = True
                total_in += in_tok
                total_out += out_tok
                # The price OpenRouter actually charged beats our pricing table.
                cost = LAST_CALL.get("cost_usd")
                if cost is None:
                    cost = estimate_cost(args.judge, judge_model, in_tok, out_tok)
                if cost is not None:
                    total_cost += cost

            record = {
                "id": qid,
                "gbag_score": score,
                **parsed,
                "judge_input_tokens": in_tok,
                "judge_output_tokens": out_tok,
                "judge_cost_usd": cost,
                # batch_size / batch_position are NOT bookkeeping: they are part of the
                # experimental condition. Measured 2026-08-06 on gemma4:31b — the same
                # case, same prompt, same 3211 input tokens, same host, seed 42,
                # temperature 0, scored faithfulness 40 when it was the first call of the
                # process and 100 when any other case preceded it. The shared system
                # prompt is computed cold on the first request and served from the prefix
                # cache afterwards; the numerical difference is enough to flip a verdict
                # sitting on the contradicted/unverifiable boundary. Reproducing a score
                # therefore requires replaying the same list in the same order, not merely
                # the same seed.
                "judge_config": {**judge_config, "batch_size": len(answers),
                                 "batch_position": i},
            }
            if served is not None:
                record["judge_served"] = served
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            n_ok += 1

            tok_info = f"  [{_fmt_tokens(in_tok)} in / {_fmt_tokens(out_tok)} out | {format_cost(cost)}]" if in_tok is not None else ""
            print(f"[{i}/{len(answers)}] {qid}: GBAG={score} (F={parsed['faithfulness']} C={parsed['completeness']} I={parsed['insight']}){tok_info}")
        except Exception as e:
            n_err += 1
            print(f"[{i}/{len(answers)}] {qid}: ERROR — {e}", file=sys.stderr)
            time.sleep(1)

    out.close()

    # Summary
    print(f"\nDone. {n_ok} scored, {n_err} errors.")
    if tokens_known:
        total_tok = total_in + total_out
        cost_display = format_cost(total_cost if total_cost > 0 else estimate_cost(args.judge, judge_model, total_in, total_out))
        print(f"Judge tokens: {total_in:,} in / {total_out:,} out (total: {total_tok:,})")
        print(f"Judge est. cost: {cost_display}")

    return 0 if n_err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

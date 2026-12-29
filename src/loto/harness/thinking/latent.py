"""Think with mixed token vectors instead of words, on a small Transformers model.

    python -m loto.harness.thinking.latent run --model Qwen/Qwen3.5-4B --revision SHA --out DIR
    python -m loto.harness.thinking report --config configs/harness/latent/modes.toml --out DIR

All modes and repeats of a problem run as one batch with the same prompt, so they share every
step. `seconds` is tokens times the measured time of one step: it compares lengths, not engines.

Sources: Soft Thinking (arXiv 2505.15778), its Gumbel variant (arXiv 2508.03440), CoTS
(arXiv 2610.20642) and SeLaR (arXiv 2604.08299), both without their lists of protected math symbols.
`steer` writes ordinary tokens and changes the activations instead (see steer.py).
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import torch

from . import problems as sets
from .modes import DEFAULT_CONFIG, load_modes
from .solve import ANSWER_RULE, Attempt, final_answer, is_right
from .steer import Steer, read_gguf

LATENT_CONFIG = DEFAULT_CONFIG.parents[1] / "latent/modes.toml"
KINDS = {
    "l00": "token",
    "l01": "soft",
    "l02": "gumbel",
    "l03": "cots",
    "l04": "selar",
    "l05": "steer",
}
CLOSE = "</think>"


@dataclass(frozen=True)
class Sampling:
    temperature: float = 0.6
    top_k: int = 20
    top_p: float = 0.95
    soft_k: int = 10  # candidates Soft Thinking mixes
    cots_k: int = 3  # the CoTS paper's value for Qwen3.5-4B
    selar_k: int = 3
    selar_gate: float = 0.5  # share of the largest entropy above which SeLaR mixes
    gumbel_t: float = 0.5
    calm_entropy: float = 0.01  # Soft Thinking stops after calm_steps steps below this entropy
    calm_steps: int = 256


@dataclass
class Row:
    kind: str
    ids: list[int]
    think_tokens: int = 0
    capped: bool = False
    calm: int = 0
    forced: list[int] | None = None  # tokens to write before the row samples again
    thinking: bool = True
    done: bool = False


def filtered(logits: torch.Tensor, s: Sampling) -> torch.Tensor:
    """Probabilities after temperature, top-k and top-p; the likeliest token always stays."""
    probs = torch.softmax(logits.float() / s.temperature, dim=-1)
    top, ids = probs.topk(min(s.top_k, probs.shape[-1]), dim=-1)
    top = top * ((top.cumsum(-1) - top) < s.top_p)
    return torch.zeros_like(probs).scatter(-1, ids, top / top.sum(-1, keepdim=True))


def step(
    logits: torch.Tensor,
    kind: str,
    table: torch.Tensor,
    s: Sampling,
    rng: torch.Generator,
) -> tuple[int, torch.Tensor, float]:
    """One row's next token (for the text), the vector the model reads next, and the entropy."""
    probs = filtered(logits, s)
    entropy = float(-(probs * probs.clamp_min(1e-12).log()).sum())
    if kind in ("soft", "gumbel"):
        top, ids = probs.topk(min(s.soft_k, probs.shape[-1]))
        top = top / top.sum()
        if kind == "gumbel":
            noise = -torch.empty_like(top).exponential_(generator=rng).log()
            top = ((top.log() + noise) / s.gumbel_t).softmax(-1)
        return int(ids[top.argmax()]), top.to(table.dtype) @ table[ids], entropy
    token = int(torch.multinomial(probs, 1, generator=rng))
    vector = table[token]
    if kind == "cots":
        first, second = logits.float().topk(2).values.softmax(-1).tolist()
        weight = second / (first + second)
        top, ids = probs.topk(min(s.cots_k, probs.shape[-1]))
        mixed = (top / top.sum()).to(table.dtype) @ table[ids]
        vector = (1 - weight) * vector + weight * mixed
    if kind == "selar":
        top, ids = probs.topk(min(s.selar_k, probs.shape[-1]))
        top = top / top.sum()
        doubt = float(-(top * top.clamp_min(1e-12).log()).sum() / math.log(max(2, s.selar_k)))
        if doubt > s.selar_gate:
            mixed = top.to(table.dtype) @ table[ids]
            vector = mixed + doubt * (mixed - table[ids[0]])  # away from the likeliest token
    return token, vector, entropy


@torch.inference_mode()
def generate(
    model: Any,
    prompt: list[int],
    kinds: list[str],
    *,
    close: list[int],
    eos: set[int],
    think_limit: int,
    answer_limit: int,
    sampling: Sampling,
    seed: int,
    steer: Steer | None = None,
) -> tuple[list[Row], float]:
    """One row per kind, all from the same prompt. `close` is `</think>` and what follows it.
    Returns the rows and the mean seconds of one step."""
    if "steer" in kinds and steer is None:
        raise ValueError("the kind steer needs a direction")
    table = model.get_input_embeddings().weight
    rows = [Row(kind, []) for kind in kinds]
    rngs = [torch.Generator(table.device).manual_seed(seed * 1009 + i) for i in range(len(rows))]
    ids = torch.tensor([prompt] * len(rows), device=table.device)
    out = model(input_ids=ids, use_cache=True, logits_to_keep=1)
    steps, started = 0, time.monotonic()
    while True:
        vectors = []
        for i, row in enumerate(rows):
            if row.done:
                vectors.append(table[prompt[-1]])  # keeps the batch whole; never read again
                continue
            vectors.append(_advance(row, out.logits[i, -1], table, sampling, rngs[i], close, eos))
            if row.thinking and row.forced is None and row.think_tokens >= think_limit:
                row.capped, row.forced = True, list(close)
            if not row.thinking and len(row.ids) - row.think_tokens >= answer_limit + len(close):
                row.done = True
        if all(row.done for row in rows):
            return rows, (time.monotonic() - started) / max(1, steps)
        batch = torch.stack(vectors).unsqueeze(1)
        if steer:  # the prompt was read without it, as with Basalt's decode-only
            steer.rows = [r.kind == "steer" and r.thinking and not r.done for r in rows]
        with steer.on(model) if steer else nullcontext():
            out = model(inputs_embeds=batch, cache=out.past_key_values, use_cache=True)
        steps += 1


def _advance(
    row: Row,
    logits: torch.Tensor,
    table: torch.Tensor,
    s: Sampling,
    rng: torch.Generator,
    close: list[int],
    eos: set[int],
) -> torch.Tensor:
    if row.forced:
        token, vector = row.forced.pop(0), None
        row.forced = row.forced or None
    else:
        kind = row.kind if row.thinking else "token"
        token, vector, entropy = step(logits, kind, table, s, rng)
        if row.thinking and kind in ("soft", "gumbel"):
            row.calm = row.calm + 1 if entropy < s.calm_entropy else 0
            if row.calm >= s.calm_steps:
                row.forced = list(close)
    if token in eos:  # not kept: its text would become part of the answer
        row.done = True
        return table[token]
    row.ids.append(token)
    if token == close[0] and row.thinking:
        row.thinking, row.forced = False, row.forced if vector is None else None
        return table[token]
    row.think_tokens += row.thinking
    return table[token] if vector is None else vector


def attempts(
    rows: list[Row], problem: sets.Problem, prompt: int, step_s: float, decode: Callable[..., str]
) -> list[Attempt]:
    result = []
    for row in rows:
        thinking, _, reply = decode(row.ids).partition(CLOSE)
        answer = final_answer(reply)
        seconds = len(row.ids) * step_s
        result.append(
            Attempt(
                correct=is_right(answer, problem.answer),
                answer=answer,
                seconds=seconds,
                llm_seconds=seconds,
                prompt_tokens=prompt,
                think_tokens=row.think_tokens,
                output_tokens=len(row.ids),
                calls=1,
                capped=row.capped,
                thinking=thinking,
                reply=reply,
            )
        )
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="latent", description=__doc__)
    parser.add_argument("command", choices=["run"])
    parser.add_argument("--model", default="Qwen/Qwen3.5-4B")
    parser.add_argument("--revision", required=True, help="the commit of the weights")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--per-category", type=int, default=5)
    parser.add_argument("--public", action="append", default=[], metavar="NAME=COUNT")
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--repeats", type=int, default=4)
    parser.add_argument("--think-tokens", type=int, default=2_048)
    parser.add_argument("--answer-tokens", type=int, default=512)
    parser.add_argument("--minutes", type=float, default=90.0)
    parser.add_argument("--modes", default="latent", help="mode and group ids, comma separated")
    parser.add_argument("--steer", type=Path, help="the direction for l05, from steer.py")
    args = parser.parse_args(argv)
    if (args.out / "attempts.jsonl").exists():
        parser.error(f"{args.out} already holds a run")

    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer: Any = AutoTokenizer.from_pretrained(args.model, revision=args.revision)
    model: Any = AutoModelForCausalLM.from_pretrained(
        args.model, revision=args.revision, dtype=torch.bfloat16
    )
    model = model.to("cuda").eval()  # device_map would need accelerate
    problems = sets.generate(args.per_category, args.seed)
    for name, count in (item.split("=") for item in args.public):
        problems += sets.public(name, int(count), args.seed)
    problems = [p for p in problems if p.category != sets.CODE]
    modes = load_modes(LATENT_CONFIG).select(args.modes.split(","))
    steer = Steer(read_gguf(args.steer)) if args.steer else None
    kinds = [KINDS[m.id] for m in modes for _ in range(args.repeats)]
    close = tokenizer.encode(CLOSE + "\n\n", add_special_tokens=False)
    if tokenizer.decode(close[:1]) != CLOSE:
        raise SystemExit(f"{CLOSE} is not one token for this model")
    ends = model.generation_config.eos_token_id
    eos = {tokenizer.eos_token_id, *(ends if isinstance(ends, list) else [ends])} - {None}
    args.out.mkdir(parents=True, exist_ok=True)
    meta = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    meta |= {"effort": "-", "sampling": asdict(Sampling())}
    (args.out / "run.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    deadline = time.monotonic() + args.minutes * 60
    with (args.out / "attempts.jsonl").open("w", encoding="utf-8") as sink:
        for n, problem in enumerate(problems):
            if time.monotonic() > deadline:
                print("時間の上限に達したので止めます。")
                return 3
            text = tokenizer.apply_chat_template(
                [
                    {"role": "system", "content": ANSWER_RULE},
                    {"role": "user", "content": problem.prompt},
                ],
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=True,
            )
            if not text.rstrip().endswith("<think>"):
                raise SystemExit("the rendered prompt does not end where the thinking starts")
            prompt = tokenizer.encode(text, add_special_tokens=False)
            rows, step_s = generate(
                model,
                prompt,
                kinds,
                close=close,
                eos=eos,
                think_limit=args.think_tokens,
                answer_limit=args.answer_tokens,
                sampling=Sampling(),
                seed=args.seed + n,
                steer=steer,
            )
            tries = attempts(rows, problem, len(prompt), step_s, tokenizer.decode)
            for i, attempt in enumerate(tries):
                record = {
                    "problem": problem.id,
                    "category": problem.category,
                    "mode": modes[i // args.repeats].id,
                    "repeat": i % args.repeats,
                    "expected": problem.answer,
                    **asdict(attempt),
                }
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")
            sink.flush()
            print(f"[{n + 1}/{len(problems)}] {problem.id}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

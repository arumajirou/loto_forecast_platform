"""Latent thinking on tiny random models: the mixing, the end of the thinking, the limits."""

from __future__ import annotations

from typing import Any

import pytest

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from loto.harness.thinking.latent import (  # noqa: E402
    KINDS,
    LATENT_CONFIG,
    Sampling,
    attempts,
    filtered,
    generate,
    step,
)
from loto.harness.thinking.modes import load_modes  # noqa: E402
from loto.harness.thinking.problems import Problem  # noqa: E402

VOCAB, CLOSE, NEWLINE, EOS = 40, 7, 8, 9
PROMPT = [1, 2, 3, 4]
ALL = [kind for kind in KINDS.values() if kind != "steer"]


@pytest.fixture(scope="module", params=["qwen2", "qwen3_5"])
def model(request: Any) -> Any:
    torch.manual_seed(0)
    size = {
        "vocab_size": VOCAB,
        "hidden_size": 32,
        "intermediate_size": 32,
        "num_attention_heads": 2,
        "num_key_value_heads": 1,
    }
    if request.param == "qwen2":
        config = transformers.Qwen2Config(**size, num_hidden_layers=2)
    else:  # the layer kinds of Qwen3.5-4B
        config = transformers.AutoConfig.for_model(
            "qwen3_5_text",
            **size,
            num_hidden_layers=2,
            head_dim=16,
            layer_types=["linear_attention", "full_attention"],
            linear_key_head_dim=16,
            linear_value_head_dim=16,
            linear_num_key_heads=2,
            linear_num_value_heads=2,
        )
    return transformers.AutoModelForCausalLM.from_config(config).eval()


def run(model: Any, kinds: list[str], sampling: Sampling, **limits: Any) -> Any:
    options = {"think_limit": 12, "answer_limit": 5, "seed": 3, "eos": {EOS}, **limits}
    return generate(model, PROMPT, kinds, close=[CLOSE, NEWLINE], sampling=sampling, **options)[0]


def test_modes_file_and_kinds_agree() -> None:
    assert set(load_modes(LATENT_CONFIG).modes) == set(KINDS)


def test_without_choice_every_kind_equals_greedy_decoding(model: Any) -> None:
    rows = run(model, ["token", "soft", "gumbel"], Sampling(top_k=1), eos=set())
    greedy = model.generate(
        torch.tensor([PROMPT]), max_new_tokens=12, do_sample=False, eos_token_id=None
    )[0, len(PROMPT) :].tolist()
    if CLOSE in greedy:
        greedy = greedy[: greedy.index(CLOSE)]
    for row in rows:
        assert row.ids[: len(greedy)] == greedy


def test_rows_do_not_influence_each_other(model: Any) -> None:
    alone = run(model, ["token"], Sampling())[0]
    together = run(model, ["token", "soft", "cots"], Sampling())[0]
    assert alone.ids == together.ids


def test_limit_closes_the_thinking_and_the_answer(model: Any) -> None:
    for row in run(model, ALL, Sampling(), eos=set()):
        assert row.ids.count(CLOSE) >= 1 and row.think_tokens <= 12
        if row.capped:
            assert row.ids[12:14] == [CLOSE, NEWLINE] and len(row.ids) == 12 + 2 + 5


def test_the_end_token_is_not_part_of_the_reply(model: Any) -> None:
    free = run(model, ["token"], Sampling(), eos=set())[0].ids
    end = free[-1]
    row = run(model, ["token"], Sampling(), eos={end})[0]
    assert row.done and row.ids == free[: free.index(end)]


def test_calm_soft_thinking_is_closed(model: Any) -> None:
    calm = Sampling(calm_entropy=99.0, calm_steps=3)
    rows = run(model, ["soft", "token"], calm, eos=set())
    assert rows[0].ids[3:5] == [CLOSE, NEWLINE] or CLOSE in rows[0].ids[:3]
    assert rows[0].think_tokens <= 3 and not rows[0].capped


def test_vectors_of_each_kind() -> None:
    table = torch.eye(4)
    logits = torch.tensor([2.0, 1.0, 0.0, -50.0])
    s = Sampling(temperature=1.0, top_p=1.0, top_k=4)
    probs = filtered(logits, s)
    rng = torch.Generator().manual_seed(0)
    token, vector, _ = step(logits, "soft", table, s, rng)
    assert token == 0 and torch.allclose(vector, probs)
    token, vector, _ = step(logits, "token", table, s, rng)
    assert torch.equal(vector, table[token])
    token, vector, _ = step(logits, "cots", table, s, rng)
    weight = float(probs[1] / (probs[0] + probs[1]))
    mixed = probs * torch.tensor([1.0, 1.0, 1.0, 0.0])
    want = (1 - weight) * table[token] + weight * mixed / mixed.sum()
    assert torch.allclose(vector, want, atol=1e-5)
    picks = {step(logits, "gumbel", table, s, rng)[0] for _ in range(60)}
    assert len(picks) > 1


def test_top_p_keeps_the_likeliest_token() -> None:
    probs = filtered(torch.tensor([5.0, 1.0, 0.0]), Sampling(top_p=0.1))
    assert probs.tolist() == [1.0, 0.0, 0.0]


def test_attempts_are_graded_after_the_thinking(model: Any) -> None:
    row = run(model, ["token"], Sampling())[0]
    problem = Problem("p", "calc", "2+3?", "5")
    text = "ANSWER: 4</think>\n\nANSWER: 5"
    [result] = attempts([row], problem, 4, 0.5, lambda ids: text)
    assert result.correct and result.thinking == "ANSWER: 4"
    assert result.seconds == len(row.ids) * 0.5


def test_selar_mixes_only_when_in_doubt() -> None:
    table = torch.eye(4)
    s = Sampling(temperature=1.0, top_p=1.0, top_k=4, selar_k=3)
    rng = torch.Generator().manual_seed(0)
    token, vector, _ = step(torch.tensor([9.0, 1.0, 0.0, 0.0]), "selar", table, s, rng)
    assert torch.equal(vector, table[token])
    logits = torch.tensor([1.0, 0.8, 0.6, -50.0])
    top = torch.softmax(logits, -1)[:3]
    doubt = float(-(top * top.log()).sum() / torch.tensor(3.0).log())
    want = torch.cat([top, torch.zeros(1)])
    want = want + doubt * (want - table[0])
    assert torch.allclose(step(logits, "selar", table, s, rng)[1], want, atol=1e-4)

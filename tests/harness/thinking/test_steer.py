"""The direction of reflection: finding it, storing it, projecting it out."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

from loto.harness.thinking import steer as st  # noqa: E402
from loto.harness.thinking.latent import Sampling, generate  # noqa: E402

WIDTH = 32


def tiny(**extra: Any) -> Any:
    torch.manual_seed(0)
    config = transformers.Qwen2Config(
        vocab_size=40,
        hidden_size=WIDTH,
        intermediate_size=32,
        num_attention_heads=2,
        num_key_value_heads=1,
        num_hidden_layers=3,
        **extra,
    )
    return transformers.AutoModelForCausalLM.from_config(config).eval()


def test_steps_are_paragraphs_with_a_label() -> None:
    text = "2+3 = 5.\nSo 5.\n\nWait, let me verify.\n\n\nDone."
    found = st.steps(text)
    assert [text[a:b] for a, b, _ in found] == ["2+3 = 5.\nSo 5.", "Wait, let me verify.", "Done."]
    assert [r for *_, r in found] == [False, True, False]


def planted(layers: int = 5) -> tuple[Any, Any, Any, Any]:
    rng = torch.Generator().manual_seed(1)
    true = torch.zeros(WIDTH)
    true[3] = 1.0
    reflective = torch.arange(200) % 3 == 0
    means = torch.randn(layers, 200, WIDTH, generator=rng)
    means[..., 0] += 20.0  # what all thinking shares
    means[2] += 4.0 * reflective[:, None] * true
    return means, reflective, torch.arange(200) // 10, true


def test_fit_finds_the_planted_layer_and_direction() -> None:
    means, reflective, group, true = planted()
    directions, scores = st.fit(means, reflective, group, keep=1, components=16)
    assert list(directions) == [2] and scores[2] > 2
    assert float(directions[2] @ true) > 0.9
    shared = means[2].mean(0)
    assert abs(float(directions[2] @ (shared / shared.norm()))) < 1e-5


def test_fit_needs_enough_steps() -> None:
    means, reflective, group, _ = planted()
    with pytest.raises(ValueError, match="needs"):
        st.fit(means[:, :40], reflective[:40], group[:40], 1, 16)


def test_gguf_round_trip(tmp_path: Path) -> None:
    d = torch.randn(WIDTH)
    d = d / d.norm()
    path = tmp_path / "v.gguf"
    st.write_gguf(path, {1: d, 12: -d}, 0.3, "tiny")
    back = st.read_gguf(path)
    assert set(back) == {1, 12}
    assert torch.allclose(back[1], 0.3 * d) and torch.allclose(back[12], -0.3 * d)
    gguf = pytest.importorskip("gguf")
    reader = gguf.GGUFReader(path)
    assert [t.name for t in reader.tensors] == ["direction.1", "direction.12"]
    assert torch.allclose(torch.tensor(reader.tensors[1].data), -0.3 * d)


def test_step_means_average_the_streams() -> None:
    model = tiny()
    seen: list[Any] = []
    hook = model.model.layers[1].register_forward_hook(lambda m, a, o: seen.append(st._hidden(o)))
    means = st.step_means(model, [1, 2, 3, 4], [(0, 2), (2, 4)], WIDTH // 2)
    hook.remove()
    want = seen[0][0, :2].unflatten(-1, (2, WIDTH // 2)).mean((0, 1))
    assert means.shape == (3, 2, WIDTH // 2) and torch.allclose(means[1, 0], want)


def test_only_steered_rows_lose_the_direction() -> None:
    model = tiny()
    d = torch.zeros(WIDTH)
    d[5] = 1.0
    seen: list[Any] = []
    ids = torch.tensor([[1, 2, 3]] * 2)

    def run(strength: float) -> Any:
        tool = st.Steer({1: d * strength})
        tool.rows = [True, False]
        with tool.on(model):
            hook = model.model.layers[1].register_forward_hook(
                lambda m, a, o: seen.append(st._hidden(o))
            )
            model(input_ids=ids)
            hook.remove()
        return seen[-1]

    part, full = run(0.3), run(1.0)
    assert torch.allclose(part[0, :, 5], 0.7 * part[1, :, 5])
    assert torch.allclose(full[0, :, 5], torch.zeros(3), atol=1e-6)
    keep = [i for i in range(WIDTH) if i != 5]
    assert torch.allclose(part[0][:, keep], part[1][:, keep])
    assert not model.model.layers[1]._forward_hooks


def test_wrong_width_is_refused() -> None:
    with pytest.raises(ValueError, match="another model"):
        with st.Steer({1: torch.ones(7)}).on(tiny()):
            pass


def test_generate_steers_only_its_kind() -> None:
    model = tiny()
    torch.manual_seed(5)
    options: dict[str, Any] = {
        "close": [7, 8],
        "eos": set(),
        "think_limit": 12,
        "answer_limit": 4,
        "sampling": Sampling(top_k=1),
        "seed": 1,
    }
    strong = st.Steer({1: torch.nn.functional.normalize(torch.randn(WIDTH), dim=0) * 4})
    with pytest.raises(ValueError, match="direction"):
        generate(model, [1, 2, 3], ["steer"], **options)
    plain = generate(model, [1, 2, 3], ["token"], **options)[0][0]
    rows = generate(model, [1, 2, 3], ["token", "steer"], steer=strong, **options)[0]
    assert rows[0].ids == plain.ids
    assert rows[1].ids[0] == plain.ids[0]  # the prompt was read without it
    assert strong.rows == [False, False] or not strong.rows[0]

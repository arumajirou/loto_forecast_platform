"""Thinking modes: what the model is told, how its thinking starts, and what constrains it."""

from __future__ import annotations

import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parents[4] / "configs/harness/thinking/modes.toml"
CLOSE_TOKEN = "@CLOSE@"
EXECUTORS = ("", "python")


@dataclass(frozen=True)
class Mode:
    id: str
    title: str
    system: str = ""
    seed: str = ""
    grammar: str = ""
    executor: str = ""
    think: bool = True
    model: str = ""  # another model name of the same server, such as a Basalt adapter entry
    think_cap: int = 0  # closes the thinking after this many tokens; 0 keeps the run's limit
    probe_every: int = 0  # asks for a trial answer each time this many tokens were thought
    probe_agree: int = 2  # equal trial answers in a row that end the thinking
    probe_doubt: int = 0  # instead: samples of each branch, asked plainly and asked with doubt

    def grammar_for(self, close_id: int) -> str:
        """The GBNF text; the thinking can only end with the model's real </think> token."""
        return self.grammar.replace(CLOSE_TOKEN, f"<[{close_id}]>")


@dataclass(frozen=True)
class ModeSet:
    modes: dict[str, Mode]
    groups: dict[str, list[str]]
    baseline: str

    def select(self, names: Iterable[str]) -> list[Mode]:
        """Modes for a mix of mode and group ids. The baseline always comes first."""
        wanted = [self.baseline]
        for name in names:
            if name in self.groups:
                wanted.extend(self.groups[name])
            elif name in self.modes:
                wanted.append(name)
            else:
                known = ", ".join([*self.groups, *self.modes])
                raise ValueError(f"unknown mode or group {name!r}; known: {known}")
        return [self.modes[name] for name in dict.fromkeys(wanted)]


def load_modes(path: Path = DEFAULT_CONFIG) -> ModeSet:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    modes: dict[str, Mode] = {}
    for raw in data["mode"]:
        entry = dict(raw)
        grammar_file = entry.pop("grammar_file", None)
        if grammar_file:
            entry["grammar"] = (path.parent / grammar_file).read_text(encoding="utf-8")
        mode = Mode(**entry)
        if mode.id in modes:
            raise ValueError(f"duplicate mode {mode.id}")
        if mode.executor not in EXECUTORS:
            raise ValueError(f"{mode.id}: unknown executor {mode.executor!r}")
        if mode.grammar and CLOSE_TOKEN not in mode.grammar:
            raise ValueError(f"{mode.id}: the grammar must end the thinking with {CLOSE_TOKEN}")
        if not mode.think and (mode.seed or mode.grammar):
            raise ValueError(f"{mode.id}: a mode without thinking has no seed or grammar")
        if mode.probe_every and (mode.grammar or mode.executor or not mode.think):
            raise ValueError(f"{mode.id}: trial answers need plain thinking")
        if min(mode.think_cap, mode.probe_every, mode.probe_doubt) < 0 or mode.probe_agree < 2:
            raise ValueError(f"{mode.id}: bad think_cap or probe setting")
        if mode.probe_doubt and not mode.probe_every:
            raise ValueError(f"{mode.id}: probe_doubt needs probe_every")
        modes[mode.id] = mode
    groups = {name: list(ids) for name, ids in data["groups"].items()}
    baseline = data["baseline"]
    missing = {i for ids in groups.values() for i in ids} | {baseline}
    missing -= set(modes)
    if missing:
        raise ValueError(f"groups name unknown modes: {sorted(missing)}")
    return ModeSet(modes, groups, baseline)

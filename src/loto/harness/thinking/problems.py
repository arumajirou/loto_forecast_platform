"""Problems with one checkable answer. Generated ones are new for every seed, so they cannot
have been in the training data; public sets are read from pinned files."""

from __future__ import annotations

import gzip
import hashlib
import itertools
import json
import random
import re
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

CODE = "code"


@dataclass(frozen=True)
class Problem:
    id: str
    category: str
    prompt: str
    answer: str = ""
    tests: str = ""  # category "code": appended to the model's program, fails by raising


def _calc(rng: random.Random) -> tuple[str, str]:
    value = rng.randint(20, 90)
    steps = [f"Start with {value}."]
    for _ in range(9):
        # Never below zero, and only large numbers get smaller, so that no step is trivial.
        small = ["add", "multiply"]
        kind = rng.choice(small if value < 100 else [*small, "subtract", "modulo", "floor"])
        if kind == "add":
            n = rng.randint(11, 499)
            value += n
            steps.append(f"Add {n}.")
        elif kind == "subtract":
            n = rng.randint(11, 99)
            value -= n
            steps.append(f"Subtract {n}.")
        elif kind == "multiply":
            n = rng.randint(3, 19)
            value *= n
            steps.append(f"Multiply by {n}.")
        elif kind == "modulo":
            n = rng.randint(101, 997)
            value %= n
            steps.append(f"Replace the number by its remainder when divided by {n}.")
        else:
            n = rng.randint(2, 9)
            value //= n
            steps.append(f"Divide by {n} and round down to a whole number.")
    return " ".join(steps) + " What is the final number?", str(value)


_TRACES = (
    """def f(n, k):
    total, x = 0, n
    while x > 0:
        x, r = divmod(x, k)
        total = total * 3 + r
        if total % 2:
            total -= 1
    return total""",
    """def f(n, k):
    seen = []
    x = n
    while x not in seen:
        seen.append(x)
        x = (x * k + 7) % 31
    return len(seen) * 100 + x""",
    """def f(n, k):
    row = [(i * k + n) % 13 for i in range(8)]
    for i in range(1, len(row)):
        if row[i] < row[i - 1]:
            row[i] += row[i - 1] // 2
    return sum(v * i for i, v in enumerate(row))""",
)


def _trace(rng: random.Random) -> tuple[str, str]:
    source = rng.choice(_TRACES)
    n, k = rng.randint(200, 4000), rng.randint(3, 9)
    scope: dict[str, Any] = {}
    exec(source, scope)  # noqa: S102 - one of the three constant programs above
    text = f"What does this Python program print?\n\n{source}\n\nprint(f({n}, {k}))"
    return text, str(scope["f"](n, k))


Clue = Callable[[dict[str, int]], bool]


def _before(a: str, b: str) -> Clue:
    return lambda place: place[a] < place[b]


def _apart(a: str, b: str, gap: int) -> Clue:
    return lambda place: abs(place[a] - place[b]) == gap


def _not_at(a: str, spot: int) -> Clue:
    return lambda place: place[a] != spot


def _logic(rng: random.Random) -> tuple[str, str]:
    names = rng.sample(["Aki", "Ben", "Chie", "Dai", "Emi", "Fumi", "Gen", "Hana"], 6)
    truth = rng.sample(names, 6)
    place = {name: i for i, name in enumerate(truth)}
    pool: list[tuple[str, Clue]] = []
    for a, b in itertools.permutations(names, 2):
        gap = place[b] - place[a]
        if gap > 0:
            pool.append((f"{a} finished before {b}.", _before(a, b)))
            if gap > 1:
                text = f"Exactly {gap - 1} runner(s) finished between {a} and {b}."
                pool.append((text, _apart(a, b, gap)))
    for a in names:
        for spot in range(6):
            if place[a] != spot:
                text = f"{a} did not finish in place {spot + 1}."
                pool.append((text, _not_at(a, spot)))
    rng.shuffle(pool)
    left = [dict(zip(order, range(6), strict=True)) for order in itertools.permutations(names)]
    clues = []
    for text, holds in pool:
        kept = [p for p in left if holds(p)]
        if len(kept) < len(left):
            clues.append(text)
            left = kept
        if len(left) == 1:
            break
    spot = rng.randrange(6)
    listing = "\n".join(f"- {c}" for c in clues)
    text = (
        f"Six runners ({', '.join(sorted(names))}) finished a race without ties.\n{listing}\n"
        f"Who finished in place {spot + 1}? Answer with the name."
    )
    return text, truth[spot]


def _gate(rng: random.Random) -> tuple[str, str]:
    need, lint, slow = rng.choice([85, 90, 95]), rng.randint(1, 3), rng.choice([240, 300])
    rows, accepted = [], 0
    for i in range(1, 13):
        total = rng.randint(37, 240)
        passed = min(total, round(total * need / 100) + rng.choice([-2, -1, 0, 0, 1, 2]))
        warnings, seconds = rng.randint(0, 4), rng.choice([slow - 1, slow, slow + 1, 120])
        waiver = rng.random() < 0.3
        rows.append(
            f"run {i}: {passed}/{total} tests passed, {warnings} warnings, {seconds} s, "
            f"waiver {'yes' if waiver else 'no'}"
        )
        speed_ok = seconds < slow or (waiver and seconds <= slow)
        accepted += passed * 100 >= need * total and warnings <= lint and speed_ok
    text = (
        f"A run is accepted when at least {need}% of its tests passed (no rounding), it has at "
        f"most {lint} warnings, and it took less than {slow} s; with a waiver exactly {slow} s "
        "is also allowed.\n" + "\n".join(rows) + "\nHow many runs are accepted?"
    )
    return text, str(accepted)


def _plan(rng: random.Random) -> tuple[str, str]:
    jobs = [(rng.randint(3, 19), rng.randint(10, 99)) for _ in range(9)]
    limit = sum(m for m, _ in jobs) * 45 // 100
    best = max(
        sum(jobs[i][1] for i in picked)
        for size in range(len(jobs) + 1)
        for picked in itertools.combinations(range(len(jobs)), size)
        if sum(jobs[i][0] for i in picked) <= limit
    )
    listing = "\n".join(f"job {i}: {m} minutes, value {v}" for i, (m, v) in enumerate(jobs, 1))
    text = (
        f"{listing}\nYou have {limit} minutes in total, and a job counts only when it is "
        "finished. What is the largest total value you can reach?"
    )
    return text, str(best)


def _dates(rng: random.Random) -> tuple[str, str]:
    day = date(rng.randint(1996, 2031), rng.randint(1, 12), rng.randint(1, 28))
    count = rng.randint(17, 60)
    skip = day + timedelta(days=rng.randint(5, 40))
    current, left = day, count
    while left:
        current += timedelta(days=1)
        if current.weekday() < 5 and current != skip:
            left -= 1
    text = (
        f"A task starts on {day.isoformat()} and needs {count} working days, counted from the "
        f"next day. Saturdays, Sundays and {skip.isoformat()} are not working days. On which "
        "date is the last working day? Answer as YYYY-MM-DD."
    )
    return text, current.isoformat()


GENERATORS: dict[str, Callable[[random.Random], tuple[str, str]]] = {
    "calc": _calc,
    "trace": _trace,
    "logic": _logic,
    "gate": _gate,
    "plan": _plan,
    "dates": _dates,
}


def generate(per_category: int, seed: int) -> list[Problem]:
    problems = []
    for category, make in GENERATORS.items():
        for i in range(per_category):
            prompt, answer = make(random.Random(f"{seed}/{category}/{i}"))
            problems.append(Problem(f"{category}-{seed}-{i:03d}", category, prompt, answer))
    return problems


PUBLIC = {
    "gsm8k": "https://raw.githubusercontent.com/openai/grade-school-math/"
    "3101c7d5072418e28b9008a6636bde82a006892c/grade_school_math/data/test.jsonl",
    "math500": "https://huggingface.co/datasets/HuggingFaceH4/MATH-500/resolve/main/test.jsonl",
    CODE: "https://raw.githubusercontent.com/openai/human-eval/"
    "b9453e8f1865df0a0057a1383767caa400acfbcf/data/HumanEval.jsonl.gz",
}


PUBLIC_SHA256 = {
    "gsm8k": "3730d312f6e3440559ace48831e51066acaca737f6eabec99bccb9e4b3c39d14",
    "math500": "35dc41080a3680858b27fa7e0533d2d547825316fc5dafe5d316f4ccc5a06132",
    CODE: "b796127e635a67f93fb35c04f4cb03cf06f38c8072ee7cee8833d7bee06979ef",
}


def _public_problem(name: str, i: int, row: dict[str, Any]) -> Problem | None:
    if name == "gsm8k":
        answer = row["answer"].split("####")[-1].strip().replace(",", "")
        return Problem(f"gsm8k-{i:04d}", name, row["question"], answer)
    if name == "math500":
        answer = row["answer"].replace(",", "").replace("\\!", "")
        if row["level"] < 4 or not re.fullmatch(r"-?\d+", answer):
            return None  # keep the hard ones whose answer needs no LaTeX comparison
        return Problem(f"math500-{i:04d}", name, row["problem"], answer)
    tests = f"{row['test']}\ncheck({row['entry_point']})\n"
    text = (
        "Complete this Python function. Reply with the whole program, imports included.\n\n"
        f"```python\n{row['prompt']}```"
    )
    return Problem(f"code-{i:04d}", CODE, text, tests=tests)


def public(
    name: str, count: int, seed: int, opener: Callable[..., Any] | None = None
) -> list[Problem]:
    """`count` problems of a public set, chosen by `seed`."""
    with (opener or urllib.request.urlopen)(PUBLIC[name], timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != PUBLIC_SHA256[name]:
        raise ValueError(f"{name}: the downloaded file is not the pinned one")
    if PUBLIC[name].endswith(".gz"):
        data = gzip.decompress(data)
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    found = [p for i, row in enumerate(rows) if (p := _public_problem(name, i, row))]
    random.Random(f"{seed}/{name}").shuffle(found)
    return found[:count]


def save(problems: Iterable[Problem], path: Path) -> str:
    text = "".join(json.dumps(asdict(p), ensure_ascii=False) + "\n" for p in problems)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load(path: Path) -> list[Problem]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Problem(**json.loads(line)) for line in lines if line.strip()]

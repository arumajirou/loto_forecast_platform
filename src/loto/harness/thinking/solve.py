"""One attempt: a problem, a mode, a seed; what came out, how long it took, was it right."""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

from .client import THINK_CLOSE, RawClient
from .languages import LANGUAGES
from .modes import Mode
from .problems import CODE, Problem
from .sandbox import RunResult
from .wording import language_of

ANSWER_RULE = "End your reply with one line `ANSWER: <value>` that holds only the final value."
PROGRAM_RULE = "Reply with exactly one ```{} code block. It must compute the result and {}."
CHOICE_RULE = "If you write a program: {} If you solve it yourself: {}"
CODE_RULE = "Reply with exactly one ```python code block that holds the whole program."
SELF_TEST_RULE = (
    " Below the function, add a few assert statements for normal and boundary cases; the program "
    "is executed and you see the error if one fails."
)
TRIAL = f"{THINK_CLOSE}\n\nANSWER: "
TRIAL_TOKENS = 32
# SABER (arXiv 2608.27963): the same question asked plainly and after doubting the thinking so far.
PLAIN = "\n\nWait, let me summarize. The answer is \\boxed{"
DOUBT = (
    "\n\nWait, I think my previous reasoning was incorrect. "
    "After correcting it, the answer is \\boxed{"
)
BRANCH_TOKENS = 10
Runner = Callable[[str, str], RunResult]  # the program and its language
Call = Callable[[str, int, int], tuple[str, str]]  # prompt, token limit, what to add to the seed


@dataclass(frozen=True)
class Settings:
    effort: str = "low"
    think_tokens: int = 12_272  # the thinking limit OpenCode uses with this model today
    answer_tokens: int = 2_048
    close_id: int = 0


@dataclass
class Attempt:
    correct: bool = False
    answer: str = ""
    seconds: float = 0.0
    llm_seconds: float = 0.0
    run_seconds: float = 0.0
    prompt_tokens: int = 0
    think_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    rounds: int = 1
    capped: bool = False
    probes: int = 0
    settled: bool = False
    prose: float = 0.0
    language: str = ""  # of the thinking, or of the reply when there was none
    thinking: str = ""
    reply: str = ""
    error: str = ""


def prose_share(text: str) -> float:
    """Share of the text's words that stand in a run of four or more plain words: 0 for formulas
    and code, near 1 for sentences. Japanese has no spaces, so its kana runs are counted."""
    words = re.findall(r"\S+", text)
    kana = sum(len(m) for m in re.findall(r"[\u3040-\u30ff\u4e00-\u9fff]{6,}", text))
    if not words:
        return 0.0
    plain = [
        re.fullmatch(r"[\"'(]?[A-Za-z][A-Za-z'’-]*[.,;:!?)\"']*", w) is not None for w in words
    ]
    inside, run = 0, 0
    for is_plain in [*plain, False]:
        if is_plain:
            run += 1
            continue
        inside += run if run >= 4 else 0
        run = 0
    return min(1.0, inside / len(words) + kana / max(1, len(text)))


def final_answer(reply: str) -> str:
    found = re.findall(r"ANSWER[*`\s]*[:：]\s*(.+)", reply)
    return found[-1] if found else ""


def normalize(value: str) -> str:
    text = value.strip().strip("`*$ ").rstrip(".").strip("`*$ ").casefold()
    number = text.replace(",", "")
    if re.fullmatch(r"-?\d+(\.0+)?", number):
        return str(int(number.split(".")[0]))
    return text


def answered_directly(reply: str, mode: Mode) -> bool:
    return not LANGUAGES[mode.executor].block(reply) and bool(final_answer(reply))


def is_right(answer: str, expected: str) -> bool:
    return normalize(answer) == normalize(expected)


def _system(problem: Problem, mode: Mode) -> str:
    if problem.category == CODE:
        rule = CODE_RULE + (SELF_TEST_RULE if mode.executor else "")
    else:
        rule = ANSWER_RULE
        if mode.executor:
            language = LANGUAGES[mode.executor]
            rule = PROGRAM_RULE.format(language.fences[0], language.output)
            if mode.optional:
                rule = CHOICE_RULE.format(rule, ANSWER_RULE)
    return f"{mode.system}\n\n{rule}".strip()


def _boxed(text: str) -> str:
    """What stands before the brace that closes the box; a long answer may be cut off."""
    depth = 0
    for at, char in enumerate(text):
        depth += {"{": 1, "}": -1}.get(char, 0)
        if depth < 0:
            return normalize(text[:at])
    return normalize(text)


def _stands(ask: Call, prompt: str, samples: int, attempt: Attempt) -> bool:
    """Whether doubt leaves the answers as they are: both branches give the same answers equally
    often. The paper also weighs token probabilities, which Basalt's raw API does not return."""
    left: list[str] = []
    for n in range(2 * samples):
        branch = PLAIN if n < samples else DOUBT
        answer = _boxed(ask(prompt + branch, BRANCH_TOKENS, n + 1)[0])
        attempt.probes += 1
        if n < samples and answer:
            left.append(answer)
        elif n >= samples and answer in left:
            left.remove(answer)
        else:
            return False  # no answer yet, or one that only doubt brings up
    return True


def _think_until_settled(
    call: Call, prompt: str, mode: Mode, limit: int, attempt: Attempt
) -> tuple[str, str]:
    """Think in pieces and ask for trial answers after each; steady answers end the thinking. The
    trials are not part of the thinking that goes on; their cost is counted."""
    text, last, same, spent = "", "", 0, 0
    while True:
        room = min(mode.probe_every, limit - spent)
        part, finish = call(prompt + text, room, 0)
        text += part
        spent += room
        if THINK_CLOSE in text or finish != "length" or spent >= limit:
            return text, finish
        if mode.probe_doubt:
            steady = _stands(call, prompt + text, mode.probe_doubt, attempt)
        else:
            reply = call(prompt + text + TRIAL, TRIAL_TOKENS, 0)[0].strip()
            trial = normalize(reply.splitlines()[0]) if reply else ""
            attempt.probes += 1
            same = same + 1 if trial and trial == last else 1
            last = trial
            steady = bool(trial) and same >= mode.probe_agree
        if steady:
            attempt.settled = True
            return text, "settled"


def _generate(
    client: RawClient,
    messages: list[dict[str, str]],
    mode: Mode,
    settings: Settings,
    seed: int,
    attempt: Attempt,
    probe: bool = False,
) -> str:
    """Think as the mode asks, then reply. Adds the cost to `attempt` and returns the reply."""

    def call(
        prompt: str, limit: int, shift: int = 0, grammar: str | None = None
    ) -> tuple[str, str]:
        done = client.complete(prompt, limit, seed + shift, grammar, mode.model)
        attempt.calls += 1
        attempt.llm_seconds += done.seconds
        attempt.prompt_tokens += done.prompt_tokens
        attempt.output_tokens += done.completion_tokens
        return done.text, done.finish

    prompt = client.render(messages, settings.effort if mode.think else "none")
    if not mode.think:
        return call(prompt, settings.answer_tokens)[0]
    if not prompt.rstrip().endswith("<think>"):
        raise ValueError("the rendered prompt does not end where the thinking starts")
    prompt += mode.seed
    grammar = mode.grammar_for(settings.close_id) if mode.grammar else None
    limit = min(settings.think_tokens, mode.think_cap or settings.think_tokens)
    if probe and mode.probe_every:
        text, finish = _think_until_settled(call, prompt, mode, limit, attempt)
    else:
        text, finish = call(prompt, limit, grammar=grammar)
    thinking, closed, reply = text.partition(THINK_CLOSE)
    attempt.think_tokens += len(client.tokenize(thinking))
    attempt.thinking += thinking
    if closed and not grammar and finish != "length":
        return reply
    if not closed and finish not in ("length", "settled") and not grammar:
        raise ValueError(f"the reply ended without {THINK_CLOSE}")
    # The thinking hit its limit, settled, or the grammar ended it: close it and get the answer.
    attempt.capped |= finish == "length" and not closed
    prompt += thinking + THINK_CLOSE + (reply or "\n\n")
    return reply + call(prompt, settings.answer_tokens)[0]


def solve(
    client: RawClient,
    problem: Problem,
    mode: Mode,
    settings: Settings,
    seed: int,
    run: Runner,
) -> Attempt:
    """`seconds` holds everything a user waits for: prompt, thinking, reply and program runs.
    The hidden tests of a code problem are grading and are not counted."""
    attempt = Attempt()
    messages = [
        {"role": "system", "content": _system(problem, mode)},
        {"role": "user", "content": problem.prompt},
    ]
    if problem.category == CODE and mode.executor not in ("", "python"):
        raise ValueError(f"{mode.id}: code problems ask for Python, not {mode.executor}")
    # A program has no short trial answer to compare, so code problems think as usual.
    probe = problem.category != CODE
    attempt.reply = _generate(client, messages, mode, settings, seed, attempt, probe)
    if mode.executor and not (mode.optional and answered_directly(attempt.reply, mode)):
        result = _execute(attempt, mode.executor, run)
        if not result.ok:
            attempt.rounds = 2
            note = f"The program failed:\n{result.stderr[-1500:]}\nSend the corrected program."
            messages += [
                {"role": "assistant", "content": attempt.reply},
                {"role": "user", "content": note},
            ]
            attempt.reply = _generate(client, messages, mode, settings, seed, attempt)
            result = _execute(attempt, mode.executor, run)
        attempt.answer = LANGUAGES[mode.executor].read(result.stdout) if result.ok else ""
    else:
        attempt.answer = final_answer(attempt.reply)
    attempt.seconds = attempt.llm_seconds + attempt.run_seconds
    attempt.prose = prose_share(attempt.thinking)
    attempt.language = language_of(attempt.thinking or attempt.reply)
    if problem.category == CODE:
        attempt.answer = ""
        attempt.correct = _passes(LANGUAGES["python"].block(attempt.reply), problem.tests, run)
    else:
        attempt.correct = is_right(attempt.answer, problem.answer)
    return attempt


def _passes(code: str, tests: str, run: Runner) -> bool:
    """The mark is printed after the last test, so a program that exits early does not pass."""
    mark = secrets.token_hex(8)
    result = run(f"{code}\n\n{tests}\nprint({mark!r})\n", "python") if code else None
    return result is not None and result.ok and result.stdout.rstrip().endswith(mark)


def _execute(attempt: Attempt, name: str, run: Runner) -> RunResult:
    language = LANGUAGES[name]
    code = language.block(attempt.reply)
    if not code:
        return RunResult(False, "", f"there was no ```{language.fences[0]} code block", 0.0)
    started = time.monotonic()
    result = run(code, name)
    attempt.run_seconds += time.monotonic() - started
    if result.ok and not language.read(result.stdout):
        return RunResult(False, "", f"it printed no answer; it must {language.output}", 0.0)
    if not result.ok and not result.stderr:  # Lean and Z3 report errors on the standard output
        return RunResult(False, "", result.stdout[:1400], 0.0)
    return result

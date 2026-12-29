"""The comparison tool against a small server that answers as Basalt's raw API does."""

from __future__ import annotations

import json
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from loto.harness.benchmark.exceptions import SafetyViolation
from loto.harness.thinking import __main__ as cli
from loto.harness.thinking import problems as sets
from loto.harness.thinking import sandbox
from loto.harness.thinking.client import RawClient, ServerError
from loto.harness.thinking.languages import LANGUAGES, tools_dir
from loto.harness.thinking.modes import DEFAULT_CONFIG, load_modes
from loto.harness.thinking.problems import CODE, Problem
from loto.harness.thinking.report import markdown, summarize
from loto.harness.thinking.solve import Settings, final_answer, normalize, prose_share, solve
from loto.harness.thinking.wording import language_of

CLOSE_ID = 7
MODES = load_modes()
Script = Callable[[dict[str, Any]], tuple[str, str]]


class Fake:
    """`script(request) -> (text, finish_reason)`. Tokens are the text's words."""

    def __init__(self) -> None:
        self.script: Script = lambda body: ("why</think>\n\nANSWER: 5", "stop")
        self.requests: list[dict[str, Any]] = []
        self.grammar = True
        self.cut = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _json(self, status: int, value: Any) -> None:
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/tokenize":
                    text = body["content"]
                    ids = [CLOSE_ID] if text == "</think>" else [1] * len(text.split())
                    return self._json(200, {"tokens": ids})
                if self.path == "/apply-template":
                    think = "<think></think>" if body["reasoning_effort"] == "none" else "<think>"
                    text = "".join(f"[{m['role']}]{m['content']}\n" for m in body["messages"])
                    return self._json(200, {"prompt": f"{text}[assistant]\n{think}"})
                fake.requests.append(body)
                if "grammar" in body and not fake.grammar:
                    return self._json(400, {"error": "start the server with --gbnf-grammar on"})
                text, finish = fake.script(body)
                self.send_response(200)
                self.end_headers()
                usage = {"prompt_tokens": 11, "completion_tokens": len(text.split())}
                chunks: list[dict[str, Any]] = [
                    {"choices": [{"text": part, "finish_reason": None}]}
                    for part in re.findall(r"\S+\s*|\s+", text)
                ]
                if not fake.cut:
                    end = {"choices": [{"text": "", "finish_reason": finish}], "usage": usage}
                    chunks.append(end)
                for chunk in chunks:
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake() -> Iterator[Fake]:
    server = Fake()
    yield server
    server.server.shutdown()
    server.server.server_close()


def attempt(fake: Fake, mode: str, problem: Problem | None = None) -> Any:
    return solve(
        RawClient(fake.url, "m"),
        problem or Problem("p-0", "calc", "2+3?", "5"),
        MODES.modes[mode],
        Settings(close_id=CLOSE_ID),
        1,
        lambda code, language: sandbox.run_program(code, language, isolated=False),
    )


def test_plain_mode_splits_thinking_from_reply(fake: Fake) -> None:
    result = attempt(fake, "r00")
    assert (result.correct, result.calls, result.think_tokens) == (True, 1, 1)
    assert result.thinking == "why" and not result.capped
    assert result.seconds == result.llm_seconds > 0


def test_seed_is_written_into_the_thinking(fake: Fake) -> None:
    attempt(fake, "r04")
    assert fake.requests[0]["prompt"].endswith("<think>Formulas only.\n")
    assert "grammar" not in fake.requests[0]


def test_no_thinking_mode_closes_the_block(fake: Fake) -> None:
    fake.script = lambda body: ("ANSWER: 5", "stop")
    result = attempt(fake, "n00")
    assert fake.requests[0]["prompt"].endswith("<think></think>")
    assert result.correct and result.think_tokens == 0


def test_thinking_at_its_limit_is_closed_and_answered(fake: Fake) -> None:
    fake.script = lambda body: (
        ("ANSWER: 5", "stop") if "</think>" in body["prompt"] else ("on and on", "length")
    )
    result = attempt(fake, "r00")
    assert result.correct and result.capped and result.calls == 2
    assert fake.requests[1]["prompt"].endswith("<think>on and on</think>\n\n")


def test_reply_at_the_limit_after_thinking_is_continued(fake: Fake) -> None:
    fake.script = lambda body: (
        ("5", "stop") if "</think>" in body["prompt"] else ("why</think>\n\nANSWER: ", "length")
    )
    result = attempt(fake, "r00")
    assert result.correct and not result.capped


@pytest.mark.parametrize("shown", ["", "</think>"])
def test_grammar_holds_the_thinking_only(fake: Fake, shown: str) -> None:
    fake.script = lambda body: (
        (f"a = 2+3 = 5\n{shown}", "stop") if "grammar" in body else ("ANSWER: 5", "stop")
    )
    result = attempt(fake, "g04")
    assert result.correct and result.calls == 2 and not result.capped
    assert f"<[{CLOSE_ID}]>" in fake.requests[0]["grammar"]
    assert "grammar" not in fake.requests[1]
    assert fake.requests[1]["prompt"].endswith("a = 2+3 = 5\n</think>\n\n")


def test_program_output_is_the_answer(fake: Fake) -> None:
    fake.script = lambda body: ("add</think>\n```python\nprint('x')\nprint(2+3)\n```", "stop")
    result = attempt(fake, "r06")
    assert result.correct and result.answer == "5" and result.run_seconds > 0


def test_optional_program(fake: Fake) -> None:
    fake.script = lambda body: ("own</think>\nANSWER: 5", "stop")
    result = attempt(fake, "r13")
    assert result.correct and result.calls == 1 and result.run_seconds == 0
    fake.script = lambda body: ("program</think>\n```python\nprint(2+3)\n```", "stop")
    result = attempt(fake, "r13")
    assert result.correct and result.run_seconds > 0


def test_failed_program_gets_one_correction(fake: Fake) -> None:
    fake.script = lambda body: (
        ("fix</think>\n```python\nprint(5)\n```", "stop")
        if "ZeroDivisionError" in body["prompt"]
        else ("add</think>\n```python\n1/0\n```", "stop")
    )
    result = attempt(fake, "r06")
    assert result.correct and result.rounds == 2 and result.calls == 2
    fake.script = lambda body: ("add</think>\nno program", "stop")
    result = attempt(fake, "r06")
    assert not result.correct and result.rounds == 2


@pytest.mark.parametrize(
    ("body", "correct"), [("return a + b", True), ("return a", False), ("raise SystemExit", False)]
)
def test_code_is_graded_by_hidden_tests(fake: Fake, body: str, correct: bool) -> None:
    program = f"def add(a, b):\n    {body}\n"
    fake.script = lambda request: (f"t</think>\n```python\n{program}```", "stop")
    problem = Problem("code-0", CODE, "write add", tests="assert add(2, 3) == 5")
    assert attempt(fake, "r00", problem).correct is correct


def test_program_that_exits_before_the_tests_does_not_pass(fake: Fake) -> None:
    fake.script = lambda body: ("t</think>\n```python\nimport sys\nsys.exit(0)\n```", "stop")
    problem = Problem("code-0", CODE, "write add", tests="assert add(2, 3) == 5")
    assert not attempt(fake, "r00", problem).correct


def test_stream_without_an_end_is_an_error(fake: Fake) -> None:
    fake.cut = True
    with pytest.raises(ServerError, match="ended early"):
        attempt(fake, "r00")


def test_only_a_local_server_is_contacted() -> None:
    with pytest.raises(SafetyViolation):
        RawClient("http://example.com", "m")


def test_modes_file() -> None:
    assert [m.id for m in MODES.select(["r04", "core"])][:2] == ["r00", "r04"]
    with pytest.raises(ValueError, match="unknown mode"):
        MODES.select(["r99"])
    for mode in MODES.modes.values():
        assert ("@CLOSE@" in mode.grammar) == bool(mode.grammar)
        assert "@CLOSE@" not in mode.grammar_for(5)


def test_generated_problems_are_stable_and_answerable() -> None:
    first = sets.generate(4, 1)
    assert first == sets.generate(4, 1)
    assert [p.prompt for p in first] != [p.prompt for p in sets.generate(4, 2)]
    assert len({p.id for p in first}) == 24 and all(p.answer for p in first)
    assert all(int(p.answer) > 0 for p in sets.generate(50, 3) if p.category == "calc")


def test_logic_clues_leave_one_order() -> None:
    import itertools

    for seed in range(5):
        prompt, answer = sets.GENERATORS["logic"](random.Random(seed))
        names = re.search(r"\((.*?)\)", prompt).group(1).split(", ")  # type: ignore[union-attr]
        spot = int(re.search(r"in place (\d)\? Answer", prompt).group(1)) - 1  # type: ignore[union-attr]
        found = set()
        for order in itertools.permutations(names):
            at = {n: i for i, n in enumerate(order)}
            ok = True
            for clue in re.findall(r"^- (.*)$", prompt, re.MULTILINE):
                who = [w for w in re.findall(r"[A-Z][a-z]+", clue) if w in at]
                if "before" in clue:
                    ok &= at[who[0]] < at[who[1]]
                elif "Exactly" in clue:
                    ok &= abs(at[who[0]] - at[who[1]]) == int(re.findall(r"\d", clue)[0]) + 1
                else:
                    ok &= at[who[0]] != int(re.findall(r"\d", clue)[0]) - 1
            if ok:
                found.add(order[spot])
        assert found == {answer}


def test_public_file_must_be_the_pinned_one() -> None:
    import io

    with pytest.raises(ValueError, match="pinned"):
        sets.public("gsm8k", 1, 1, lambda url, timeout: io.BytesIO(b"{}"))


@pytest.mark.parametrize("line", ["ANSWER：1638", "**ANSWER**: 1,638", "ANSWER: `1638`."])
def test_answer_line_spellings(line: str) -> None:
    assert normalize(final_answer(f"so\n{line}")) == "1638"


def test_report_grades_stored_replies_again() -> None:
    row = {"error": "", "category": "calc", "reply": "ANSWER：5", "answer": "", "expected": "5"}
    assert cli.regrade({**row, "correct": False}, MODES.modes["n00"])["correct"]
    assert not cli.regrade({**row, "correct": False}, MODES.modes["r06"])["correct"]


def test_sandbox_shows_every_directory_python_links_through(tmp_path: Path) -> None:
    real, alias, venv = tmp_path / "3.13.13", tmp_path / "3.13", tmp_path / "venv"
    for folder in (real / "bin", venv / "bin"):
        folder.mkdir(parents=True)
    (real / "bin/python").touch()
    alias.symlink_to(real)
    (venv / "bin/python").symlink_to(alias / "bin/python")
    assert str(alias) in sandbox._python_roots(venv / "bin/python")


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("We need the sum, so it is 5 and that is the answer.", "英語"),
        ("まず合計を求めます。total は 5 です。", "日本語"),
        ("先计算总数,然后得到答案 x = 5。", "中国語"),
        ("먼저 합계를 구합니다. 답은 5입니다.", "韓国語"),
        ("Primero la suma de los números es 5, por lo que no es par.", "スペイン語"),
        ("Zuerst ist die Summe der Zahlen 5, also ist das nicht gerade.", "ドイツ語"),
        ("n = 5\nx = n*2 = 10\nACCEPT", "記号だけ"),
        ("x + y = 7, y = 3, y > 2: no, no, y = 4", "記号だけ"),
        ("The name is 東京 and we need the length of it, so that is 2.", "英語"),
    ],
)
def test_language_of_the_thinking(text: str, language: str) -> None:
    assert language_of(text) == language


def test_answers_and_prose() -> None:
    assert normalize(" **1,234.0** ") == "1234" == normalize("1234.")
    assert normalize("Aki") == normalize("aki.")
    assert prose_share("rate = 85/100\nrate < 0.9 -> REJECT") == 0
    assert prose_share("First we need to compute the rate of tests.") == 1
    assert prose_share("まず合格率を計算する必要があります") > 0.9


def record(problem: str, mode: str, correct: bool, seconds: float) -> dict[str, Any]:
    return {
        "problem": problem, "category": "calc", "mode": mode, "repeat": 0, "correct": correct,
        "seconds": seconds, "llm_seconds": seconds, "think_tokens": 10, "output_tokens": 20,
        "prose": 0.0, "capped": False, "error": "",
    }  # fmt: skip


def test_report_compares_the_same_problems() -> None:
    rows = [record(f"p{i}", "r00", True, 10.0) for i in range(40)]
    rows += [record(f"p{i}", "r04", i % 2 == 0, 5.0) for i in range(30)]
    result = summarize(rows, "r00")["modes"]["r04"]
    assert (result["problems"], result["time_ratio"], result["accuracy_gain"]) == (30, 0.5, -0.5)
    assert result["seconds_per_correct"] == 10
    assert result["accuracy_gain_95"][1] < 0 and result["time_ratio_95"] == (0.5, 0.5)
    text = markdown(summarize(rows, "r00"), {"r00": "基準"}, {"model": "m"})
    assert "速い、正答率が下がった" in text


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "available", lambda language: "")
    monkeypatch.setattr(cli.run_all, "__kwdefaults__", {
        "run": lambda code, language: sandbox.run_program(code, language, isolated=False)
    })  # fmt: skip


def test_run_resumes_and_reports(fake: Fake, tmp_path: Path, quick: None, capsys: Any) -> None:
    args = ["run", "--base-url", fake.url, "--model", "m", "--modes", "r04", "--out", str(tmp_path)]
    args += ["--per-category", "1"]
    assert cli.main(args) == 0
    log = tmp_path / "attempts.jsonl"
    assert len(log.read_text().splitlines()) == 12
    log.write_text(log.read_text()[:-40])  # as if the machine stopped while writing
    before = len(fake.requests)
    assert cli.main(args) == 0
    assert len(log.read_text().splitlines()) == 12
    assert len(fake.requests) - before == 2  # the probe and the one lost attempt
    assert "数式・記号" in (tmp_path / "report.md").read_text()
    both = tmp_path / "both.html"
    assert cli.main(["html", "--runs", str(tmp_path), str(tmp_path), "--html", str(both)]) == 0
    text = both.read_text()
    assert text.count("<section>") == 2 and "数式・記号" in text and "http" not in text
    with pytest.raises(SystemExit, match="別の設定"):
        cli.main([*args, "--effort", "high"])
    assert cli.main([*args[:-1], "1", "--minutes", "0"]) == 0  # nothing left to do


def test_time_limit_and_repeated_errors_stop_the_run(
    fake: Fake, tmp_path: Path, quick: None
) -> None:
    client, modes = RawClient(fake.url, "m"), MODES.select(["r04"])
    said: list[str] = []
    problems = sets.generate(2, 1)

    def start(out: Path, deadline: float) -> bool:
        out.mkdir()
        return cli.run_all(client, problems, modes, Settings(), out, repeats=1, deadline=deadline,
                           say=said.append)  # fmt: skip

    assert not start(tmp_path / "late", 0.0)
    fake.cut = True
    assert not start(tmp_path / "broken", time.monotonic() + 60)
    assert "エラーが5回続いた" in said[-1]
    assert len(cli._read(tmp_path / "broken" / "attempts.jsonl")) == 5


def test_check_names_what_is_missing(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "available", lambda language: "no bwrap")
    fake.grammar = False
    fake.script = lambda body: ("no mark here", "stop")
    bad = cli.check(RawClient(fake.url, "m"), MODES.select(["g04"]), lambda text: None)
    assert len(bad) == 3
    assert "見えない" in bad[0] and "--gbnf-grammar on" in bad[1] and "no bwrap" in bad[2]


@pytest.mark.parametrize("name", [n for n in LANGUAGES if n != "python"])
def test_language_runs_isolated(name: str) -> None:
    if not tools_dir().is_dir() or sandbox.available():
        pytest.skip("needs scripts/harness/thinking_tools.sh and bwrap")
    assert sandbox.available(name) == ""
    broken = sandbox.run_program("this is ( not a program", name)
    assert not broken.ok and broken.stdout + broken.stderr


@pytest.mark.parametrize("name", LANGUAGES)
def test_skill_example_runs(name: str) -> None:
    text = (DEFAULT_CONFIG.parent / "skills" / f"{name}.md").read_text(encoding="utf-8")
    code = LANGUAGES[name].block(text)
    assert code and len(text) < 3000
    if name != "python" and not tools_dir().is_dir() or sandbox.available():
        pytest.skip("needs scripts/harness/thinking_tools.sh and bwrap")
    result = sandbox.run_program(code, name)
    assert result.ok and LANGUAGES[name].read(result.stdout), result.stderr


def test_skill_is_the_only_difference() -> None:
    for run, skilled in zip(MODES.groups["lang-run"], MODES.groups["lang-skill"][1:], strict=True):
        a, b = MODES.modes[run], MODES.modes[skilled]
        assert (a.seed, a.executor) == (b.seed, b.executor)
        assert b.system.startswith(a.system) and "# Skill" in b.system
    assert MODES.modes["r06s"].system.startswith(MODES.modes["r06"].system)


def test_answers_of_solvers_and_code_blocks() -> None:
    smt, datalog = LANGUAGES["smt"], LANGUAGES["datalog"]
    assert smt.read('sat\n((answer "Fumi"))\n') == "Fumi" and smt.read("unsat\n") == ""
    assert smt.read("sat\n((answer (- 5)))\n") == "-5"
    assert LANGUAGES["haskell"].read('"Fumi"\n') == "Fumi"
    assert datalog.read("answer(42)\nSATISFIABLE\n") == "42"
    assert smt.block("```smt2\n(check-sat)\n```") == "(check-sat)\n"
    assert LANGUAGES["go"].block("```python\nprint(1)\n```") == ""


def test_program_in_another_language(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    fake.script = lambda body: ("plan</think>\n```lua\nprint(2+3)\n```", "stop")
    ran = []

    def run(code: str, language: str) -> sandbox.RunResult:
        ran.append((code, language))
        return sandbox.RunResult(True, "5\n", "", 0.1)

    mode, problem = MODES.modes["r18x"], Problem("p-0", "calc", "2+3?", "5")
    client, settings = RawClient(fake.url, "m"), Settings(close_id=CLOSE_ID)
    assert solve(client, problem, mode, settings, 1, run).correct
    assert ran == [("print(2+3)\n", "lua")]
    with pytest.raises(ValueError, match="code problems"):
        solve(client, Problem("c-0", "code", "add", "", "pass"), mode, settings, 1, run)


@pytest.mark.skipif(bool(sandbox.available()), reason="bwrap cannot run here")
def test_sandbox_has_no_network_no_home_and_a_time_limit() -> None:
    code = (
        "import os, socket\n"
        f"print(os.path.exists({str(DEFAULT_CONFIG)!r}), len(os.environ))\n"
        "try:\n    socket.create_connection(('1.1.1.1', 53), 2)\n"
        "except OSError:\n    print('offline')\n"
    )
    result = sandbox.run_program(code)
    assert result.stdout.split()[0] == "False" and "offline" in result.stdout
    assert "stopped" in sandbox.run_program("while True: pass", timeout=1).stderr


def _probing(trials: list[str], thoughts: list[tuple[str, str]]) -> Script:
    """Thinking pieces in order; a trial answer for every prompt that ends in `ANSWER: `."""
    pieces, answers = iter(thoughts), iter(trials)

    def script(body: dict[str, Any]) -> tuple[str, str]:
        if body["prompt"].endswith("ANSWER: "):
            return next(answers), "stop"
        if "</think>" in body["prompt"]:
            return "ANSWER: 5", "stop"
        return next(pieces)

    return script


def test_equal_trial_answers_end_the_thinking(fake: Fake) -> None:
    fake.script = _probing(["4", "**5**\nmore", "5"], [("a ", "length")] * 9)
    result = attempt(fake, "e02")
    assert (result.probes, result.settled, result.capped, result.correct) == (3, True, False, True)
    assert result.thinking == "a a a "  # the trials are not part of the thinking
    assert fake.requests[2]["prompt"].endswith("<think>a ")
    assert fake.requests[-1]["prompt"].endswith("a a a </think>\n\n")
    assert result.calls == 7 and result.output_tokens == 3 + 4 + 2


def _doubted(rounds: list[tuple[list[str], list[str]]]) -> Script:
    """For each round, the answers asked plainly and the ones asked with doubt."""
    plain = iter([a for p, _ in rounds for a in p])
    doubt = iter([a for _, d in rounds for a in d])

    def script(body: dict[str, Any]) -> tuple[str, str]:
        if body["prompt"].endswith("boxed{"):
            doubted = "was incorrect" in body["prompt"]
            return next(doubt if doubted else plain), "length"
        if "</think>" in body["prompt"]:
            return "ANSWER: 5", "stop"
        return "a ", "length"

    return script


def test_answers_that_survive_doubt_end_the_thinking(fake: Fake) -> None:
    four = ["5}.", "**5**} so", "6}", "5"]
    fake.script = _doubted([(four, ["7}"]), (four, ["6}", "5} x", "5}", "5}"])])
    result = attempt(fake, "a04")
    assert result.settled and result.correct and result.thinking == "a a "
    assert result.probes == 5 + 8  # an answer only doubt brings up ends the first round early
    asked = [r for r in fake.requests if r["prompt"].endswith("boxed{")]
    assert {r["max_tokens"] for r in asked} == {10}
    assert len({r["seed"] for r in asked}) == 8  # or every sample would be the same
    assert fake.requests[-1]["prompt"].endswith("a a </think>\n\n")


def test_a_boxed_answer_may_hold_braces(fake: Fake) -> None:
    fake.script = _doubted([(["\\frac{1}{2}} is"], ["\\frac{1}{3}}"]), (["x_{1}}"], ["x_{1}}."])])
    result = attempt(fake, "a01")
    assert (result.settled, result.probes, result.thinking) == (True, 4, "a a ")


def test_empty_trial_answers_never_settle(fake: Fake) -> None:
    fake.script = _probing(["", " ", ""], [("a ", "length")] * 3 + [("b</think>ANSWER: 5", "stop")])
    result = attempt(fake, "e02")
    assert (result.settled, result.probes, result.correct) == (False, 3, True)


def test_probing_keeps_the_thinking_limit(fake: Fake) -> None:
    fake.script = _probing([str(n) for n in range(9)], [("a ", "length")] * 9)
    settings = Settings(think_tokens=600, close_id=CLOSE_ID)
    problem = Problem("p-0", "calc", "2+3?", "5")
    result = solve(RawClient(fake.url, "m"), problem, MODES.modes["e02"], settings, 1, no_run)
    assert result.capped and not result.settled
    assert [r["max_tokens"] for r in fake.requests[::2]] == [256, 256, 88]


def test_code_problems_are_not_probed(fake: Fake) -> None:
    fake.script = lambda body: ("why</think>```python\nx = 1\n```", "stop")
    result = attempt(fake, "e02", Problem("c-0", CODE, "x?", tests="assert x == 1"))
    assert result.correct and result.probes == 0
    assert fake.requests[0]["max_tokens"] == Settings.think_tokens


def test_think_cap_closes_the_thinking(fake: Fake) -> None:
    fake.script = lambda body: (
        ("ANSWER: 5", "stop") if "</think>" in body["prompt"] else ("on and on", "length")
    )
    result = attempt(fake, "b05")
    assert fake.requests[0]["max_tokens"] == 512 and result.capped and result.correct


def no_run(code: str, language: str = "") -> sandbox.RunResult:
    raise AssertionError("nothing to run")


def test_a_mode_can_name_an_adapter_of_the_server(fake: Fake) -> None:
    attempt(fake, "s05")
    attempt(fake, "r00")
    assert [r["model"] for r in fake.requests] == ["qwen4-steered", "m"]

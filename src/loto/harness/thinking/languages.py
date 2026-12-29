"""Languages a program can be written in: how it is run, and what its output must look like."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

LAST_LINE = "print only the final value on its last line"


def tools_dir() -> Path:
    """Where scripts/harness/thinking_tools.sh put the compilers and interpreters."""
    default = "~/.local/share/thinking-tools"
    return Path(os.getenv("THINKING_TOOLS") or default).expanduser()


@dataclass(frozen=True)
class Language:
    fences: tuple[str, ...]  # names a code block may carry; the first is the one asked for
    file: str
    argv: tuple[str, ...]  # {tools} and {file} are filled in
    output: str = LAST_LINE
    env: dict[str, str] = field(default_factory=dict)
    ok_codes: tuple[int, ...] = (0,)
    answer: str = ""  # pattern of the answer in the output; empty: the last line is the answer
    probe: str = ""  # a program whose answer is 42

    def block(self, reply: str) -> str:
        """The last code block, with the asked name or without one."""
        names = "|".join(map(re.escape, self.fences))
        found = re.findall(
            rf"```(?:{names})?[ \t]*\n(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE
        )
        return found[-1] if found else ""

    def read(self, stdout: str) -> str:
        """The answer in the output, in plain notation: `"Fumi"` is Fumi and `(- 5)` is -5."""
        if self.answer:
            found = re.findall(self.answer, stdout)
        else:
            found = stdout.strip().splitlines()
        value = found[-1].strip().strip('"') if found else ""
        return re.sub(r"^\(- ([\d.]+)\)$", r"-\1", value)


_GFORTH = "{tools}/gforth/usr"
_IR = """@f = private constant [4 x i8] c"%d\\0A\\00"
declare i32 @printf(ptr, ...)
define i32 @main() {
  %a = mul i32 6, 7
  call i32 (ptr, ...) @printf(ptr @f, i32 %a)
  ret i32 0
}
"""

LANGUAGES = {
    "python": Language(("python", "py"), "main.py", (), probe="print(6 * 7)"),
    "lean": Language(
        ("lean", "lean4"),
        "main.lean",
        ("{tools}/bin/lean", "-j1", "-s", "65536", "-M", "1500", "{file}"),
        "use core Lean 4 only (no Mathlib) and end with one `#eval` that prints only the final "
        "value",
        probe="def a := 6 * 7\nexample : a = 42 := by decide\n#eval a",
    ),
    "prolog": Language(
        ("prolog", "pl"),
        "main.pl",
        ("{tools}/bin/swipl", "-q", "-g", "main", "-t", "halt", "{file}"),
        "be for SWI-Prolog, define `main/0`, and `main` must print only the final value",
        probe="main :- X is 6*7, writeln(X).",
    ),
    "go": Language(
        ("go", "golang"),
        "main.go",
        ("{tools}/bin/go", "run", "{file}"),
        env={
            "GOROOT": "{tools}/go",
            "GOCACHE": "{tools}/gocache",
            "GOPATH": "/tmp/gopath",
            "GOTOOLCHAIN": "local",
            "GOFLAGS": "-p=2",
            "GOTELEMETRY": "off",
            "GODEBUG": "goindex=0",  # its index of the standard library needs a writable cache
        },
        probe='package main\n\nimport "fmt"\n\nfunc main() { fmt.Println(6 * 7) }',
    ),
    "lisp": Language(
        ("lisp", "commonlisp", "common-lisp", "cl"),
        "main.lisp",
        ("{tools}/bin/sbcl", "--dynamic-space-size", "1024", "--script", "{file}"),
        "be Common Lisp for SBCL without libraries and " + LAST_LINE,
        probe='(format t "~a~%" (* 6 7))',
    ),
    "lua": Language(("lua",), "main.lua", ("{tools}/bin/lua", "{file}"), probe="print(6 * 7)"),
    "smt": Language(
        ("smt2", "smt", "smtlib", "smt-lib", "lisp"),
        "main.smt2",
        ("{tools}/z3/bin/z3", "{file}"),
        "be SMT-LIB 2 for Z3, declare a constant named `answer` (Int, Real or String) that equals "
        "the final value, and end with `(check-sat)` and `(get-value (answer))`",
        answer=r"\(\(answer\s+(.+?)\)\)\s*$",
        probe="(declare-const answer Int)\n(assert (= answer (* 6 7)))\n(check-sat)\n"
        "(get-value (answer))",
    ),
    "forth": Language(
        ("forth", "fs"),
        "main.fs",
        (
            _GFORTH + "/bin/gforth",
            "-p",
            _GFORTH + "/image:" + _GFORTH + "/common",
            "{file}",
            "-e",
            "bye",
        ),
        "be for Gforth and " + LAST_LINE,
        env={"LD_LIBRARY_PATH": _GFORTH + "/image"},
        probe=": main 6 7 * . cr ; main",
    ),
    "haskell": Language(
        ("haskell", "hs"),
        "main.hs",
        ("{tools}/bin/runghc", "{file}"),
        "use only the packages that come with GHC and " + LAST_LINE,
        probe="main :: IO ()\nmain = print (6 * 7 :: Int)",
    ),
    "datalog": Language(
        ("datalog", "asp", "clingo", "prolog", "lp"),
        "main.lp",
        ("{tools}/bin/clingo", "--outf=0", "-V0", "{file}"),
        "be Datalog facts and rules in the syntax of clingo, derive exactly one fact "
        "`answer(X)` that holds the final value, and end with `#show answer/1.`",
        ok_codes=(0, 10, 30),
        answer=r"\banswer\((.+?)\)(?=\s|$)",
        probe="num(6). answer(X*7) :- num(X). #show answer/1.",
    ),
    "llvm": Language(
        ("llvm", "ll", "llvmir", "llvm-ir"),
        "main.ll",
        ("{tools}/bin/lli", "{file}"),
        "be textual LLVM IR for LLVM 20 with opaque pointers (`ptr`), and `main` must print only "
        "the final value with `printf`",
        probe=_IR,
    ),
}

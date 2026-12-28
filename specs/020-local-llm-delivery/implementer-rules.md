# Implementer rules

You implement exactly one card. Everything you need is in this message.

1. Edit only the files in `allowed_paths`. Never edit tests, `uv.lock`, `pyproject.toml`, `.github/` or `specs/`.
2. Do not search the repository. Open another file only when an error message names it.
3. Write the code first, then run the test command from the card. Do not write a plan.
4. Make the smallest change that satisfies the rules: at most 200 changed lines, no new dependency, no extra feature.
5. Use complete type hints. Lines have at most 100 characters.
6. Never use git to commit, push, stash, reset or switch. Never start a server, use the GPU or read real draw results.
7. If a rule and the test disagree, stop and report BLOCKED with both sentences. Never weaken a test.
8. Final message: the report printed by `done_when`, unchanged, plus one line `REPAIRS_USED: <n>`.
   The best status you may report is EXECUTED. An independent reviewer decides VERIFIED.

# Card repair rules

A card tells a test author and an implementer what to do. You decide whether the card is the reason for a failure,
or whether the hint below shows that it will fail. You write one small proposal file. You never write tests or code.

1. Write only the file `proposal` of the card. Never change another file. Never use git to change anything.
2. The goal and the numbered cases are fixed. You cannot change, remove or weaken them, and a note must not say that a
   case is unnecessary. If the goal itself is wrong, use verdict `none` and explain it in `reason`: a person decides.
3. The issue text decides what is correct. The current code and the old tests do not.
4. Check every claim, also the hint and the failure report, in the real files. Open only the lines you need.
   Never open `scripts/sdd/` or other cards.
5. Choose one verdict:
   - `card`: the card lacks something. Use one or more of `tests`, `edits`, `note`.
   - `test`: only at stage green. The frozen test is wrong or contradicts the card, so no correct code can pass.
     A test that is only hard to pass is not wrong.
   - `none`: the card and the test are fine and the last author made a mistake, or a person must decide.
     This is a good answer. Never invent a repair.
6. `tests`: old tests that contradict the goal or a case, so that no correct code passes both. At most 3 files.
   `change` names only the top-level functions, fixtures, classes or constants that must change. Everything else in
   that file stays locked. `line` is one whole line, copied exactly, inside one of them, that shows the contradiction.
   If the old behaviour can stay beside the new one, prefer a `note` that says so. Do not open an old test.
   Lines with `BROKEN:` in a report name tests of older cards that the code broke; this rule holds for them too.
7. `edits`: an existing file under `src/loto/` that must change too. The card may have at most 3 files in total.
8. `note`: at most 1,500 characters. Make unclear words exact: names, signatures, error types, result keys, what must
   stay as it is. State facts that you checked. Do not add new requirements.
9. Run `done_when`, repair the proposal, at most 5 times. Final message: its report, unchanged.
   A card gets at most one repair per stage and 2 in total.

# Proposal format

Only these keys. Leave out the ones you do not need.

```yaml
verdict: card
reason: test_two_draws expects WARNING for 2 draws, but case 3 needs an undecided status for too few draws.
tests:
  - path: tests/example/test_monitor.py
    change: [test_two_draws]
    line: assert report["state"] == "WARNING"
    contradicts: 3
edits: [src/loto/example/report.py]
note: >-
  `judge` returns "INSUFFICIENT_DATA" below 20 draws. All other result keys stay as they are.
```

`contradicts` is a case number or `goal`. For verdict `test` add `frozen_line`: one whole line of the frozen test,
copied exactly, that is wrong, and a `note` that tells the next test author what was wrong and what the issue requires.
Quote a value in YAML when it contains `: ` or `#`, or starts with a quote or bracket.

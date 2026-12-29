# Skill: solve a task with Lean 4 (core only, no Mathlib)

1. Copy the data into `def` lists. Use `Nat`, or `Int` when a value can be negative (`Nat` subtraction stops at 0).
2. Write loops with `Id.run do`, `let mut` and `for x in list do`. `[0:n]` is a range without `n`. Recursive functions that Lean cannot prove to end need `partial def`.
3. Tuples: `x.1`, `x.2.1`. Lists: `.map`, `.filter`, `.foldl`, `.length`, `.contains`, `.zip`, `xs[i]!`. Strings: `s!"{x}"`.
4. There are no dates and no permutations in the core library: write small helpers as below.
5. State facts that can be computed with `example : ... := by decide` only when they are small. End with one `#eval`; use `#eval IO.println s` for text.

```lean
def insertAll (x : α) : List α → List (List α)
  | [] => [[x]]
  | y :: ys => (x :: y :: ys) :: (insertAll x ys).map (y :: ·)

def perms : List α → List (List α)
  | [] => [[]]
  | x :: xs => (perms xs).flatMap (insertAll x)

def leap (y : Nat) : Bool := (y % 4 == 0 && y % 100 != 0) || y % 400 == 0
def monthDays (y m : Nat) : Nat :=
  if m == 2 then (if leap y then 29 else 28) else if [4, 6, 9, 11].contains m then 30 else 31
def nextDay (d : Nat × Nat × Nat) : Nat × Nat × Nat :=
  let (y, m, k) := d
  if k < monthDays y m then (y, m, k + 1) else if m < 12 then (y, m + 1, 1) else (y + 1, 1, 1)

def answer : Nat := Id.run do
  let mut best := 0
  for p in perms [1, 2, 3] do
    if p[0]! < p[2]! then best := best + 1
  return best

example : nextDay (2024, 2, 29) = (2024, 3, 1) := by decide
#eval answer
```

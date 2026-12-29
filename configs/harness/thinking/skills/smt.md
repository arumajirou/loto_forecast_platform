# Skill: solve a task with SMT-LIB 2 for Z3

1. Everything is prefix: `(+ a b)`, `(* 3 x)`, `(<= x 5)`, `(- 5)` for minus five. Declare each constant with its type.
2. For a chain of computations use one constant per step: `(define-fun s1 () Int (+ s0 7))`. `div` and `mod` round down for positive divisors.
3. For an order of people give each an Int place, bound it, and use `distinct`. For choices use Bool and `(ite b 1 0)`.
4. To find the largest or smallest value use `(maximize e)` or `(minimize e)` before `(check-sat)`.
5. Loops with a known number of steps are written out step by step. The last lines are `(check-sat)` and `(get-value (answer))`. For a name, make `answer` a String and select it with `ite`.

```smt2
(declare-const a Int)
(declare-const b Int)
(declare-const c Int)
(assert (and (<= 1 a 3) (<= 1 b 3) (<= 1 c 3) (distinct a b c)))
(assert (< a c))
(assert (not (= b 1)))
(assert (not (= b 3)))
(declare-const answer String)
(assert (= answer (ite (= a 1) "a" (ite (= b 1) "b" "c"))))
(check-sat)
(get-value (answer))
```

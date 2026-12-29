# Skill: solve a task with Datalog in clingo

1. Facts and rules end with a dot. Variables start with a capital letter, names with a small one; write text as `"Text"`.
2. Only integers exist. `/` cuts toward zero, `\` is the remainder. Every variable in a rule must appear in a positive fact of its body, or be computed from one with `Y = X + 1`.
3. A computation in steps carries its step number: `s(I+1, X*3) :- s(I, X), step(I).` Give it an end condition, or it never stops.
4. A choice is `{ pick(I) : item(I) }.`, a forbidden case is `:- condition.`. Sums and counts: `S = #sum { W,I : pick(I), item(I,W) }`, `N = #count { X : p(X) }`.
5. For the best value do not use `#maximize`; collect the reachable values in rules and take `M = #max { V : reach(V) }`. The last line is `#show answer/1.`

```datalog
item(1,3,10). item(2,4,12). item(3,5,15).
reach(0,0,0).
reach(I,W,V) :- reach(I-1,W,V), item(I,_,_).
reach(I,W+A,V+B) :- reach(I-1,W,V), item(I,A,B), W+A <= 8.
answer(M) :- M = #max { V : reach(3,_,V) }.
#show answer/1.
```

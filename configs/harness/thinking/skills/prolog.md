# Skill: solve a task with SWI-Prolog

1. Write the data as facts. Everything runs from `main/0`; if a goal in it fails, the program fails.
2. `is` computes, `=:=`, `<`, `>=` compare numbers, `=` only unifies. `//` cuts toward zero, `div` and `mod` round down. `rdiv` gives exact fractions.
3. Search with `permutation/2`, `member/2`, `nth1/3`, `between/3`. Count or sum with `aggregate_all(count, G, N)`, `aggregate_all(sum(X), G, S)`, `aggregate_all(max(X), G, M)`.
4. Loops are recursion with a stop clause and a cut `!`, or `foldl/4`. Variables cannot be reassigned: use X0, X1, X2.
5. Dates: `date_time_stamp/2` and `format_time/3`; the weekday comes from `day_of_the_week(date(Y,M,D), W)` with Monday 1. Print with `writeln/1` once.

```prolog
:- use_module(library(lists)).
:- use_module(library(aggregate)).

item(a, 3, 10).
item(b, 4, 12).
item(c, 5, 15).

subset_of([], []).
subset_of([X|Xs], [X|Ys]) :- subset_of(Xs, Ys).
subset_of([_|Xs], Ys) :- subset_of(Xs, Ys).

value(Limit, V) :-
    findall(I, item(I, _, _), All),
    subset_of(All, Pick),
    aggregate_all(sum(W), (member(I, Pick), item(I, W, _)), Weight),
    Weight =< Limit,
    aggregate_all(sum(P), (member(I, Pick), item(I, _, P)), V).

next_day(date(Y,M,D), date(Y2,M2,D2)) :-
    date_time_stamp(date(Y,M,D,12,0,0,0,-,-), S), S1 is S + 86400,
    stamp_date_time(S1, date(Y2,M2,D2,_,_,_,_,_,_), 'UTC').

main :-
    next_day(date(2024,2,28), date(_, 2, 29)),
    aggregate_all(max(V), value(8, V), Best),
    writeln(Best).
```

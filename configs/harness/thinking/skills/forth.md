# Skill: solve a task with Gforth

1. Write the stack effect of every word: `( before -- after )`. Keep words short and at most three items on the stack; put the rest into `variable` or `value`.
2. `x value v` creates, `to v` changes, `v` reads. `create data 3 , 5 ,` makes a table, read with `data i cells + @`.
3. `if ... else ... then` and `do ... loop` work only inside a `:` definition. `n 0 do ... loop` runs i from 0 to n-1; `begin ... while ... repeat` for the rest.
4. `/` and `mod` round down, `/mod ( a b -- rem quot )`. True is -1. `max` and `min` exist. Subsets: loop over a mask and test `1 i lshift and`.
5. Define a word before you use it. Print with `.` for numbers or `type` for text, then `cr`.

```forth
create weight 3 , 4 , 5 ,
create worth 10 , 12 , 15 ,
0 value best
0 value w
0 value p
: try ( mask -- )
  0 to w 0 to p
  3 0 do
    dup 1 i lshift and if
      weight i cells + @ w + to w
      worth i cells + @ p + to p
    then
  loop drop
  w 8 <= if p best max to best then ;
: main ( -- ) 8 0 do i try loop best . cr ;
main
```

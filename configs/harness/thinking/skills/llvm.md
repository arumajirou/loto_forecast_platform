# Skill: solve a task with LLVM IR (LLVM 20, run by lli)

1. Every value is assigned once: `%name = ...`. For variables that change use `alloca`, `store` and `load`; that is easier than `phi`.
2. Pointers are just `ptr`. Load needs the type: `%v = load i64, ptr %p`. Constants go directly into the instruction.
3. Every block starts with a label and ends with exactly one `br` or `ret`. Use named values only; unnamed `%0`, `%1` must be numbered without gaps.
4. `sdiv` and `srem` cut toward zero. `icmp slt`, `sle`, `sgt`, `sge`, `eq`, `ne` give an `i1`; `select i1 %c, i64 %a, i64 %b` picks a value.
5. The size of a string constant counts `\0A` and `\00` as one byte each. Print with `printf` and `%ld` for i64, then `ret i32 0`.

```llvm
@fmt = private constant [5 x i8] c"%ld\0A\00"
@data = private constant [3 x i64] [i64 10, i64 12, i64 15]
declare i32 @printf(ptr, ...)

define i32 @main() {
entry:
  %i = alloca i64
  %sum = alloca i64
  store i64 0, ptr %i
  store i64 0, ptr %sum
  br label %loop
loop:
  %k = load i64, ptr %i
  %go = icmp slt i64 %k, 3
  br i1 %go, label %body, label %done
body:
  %p = getelementptr [3 x i64], ptr @data, i64 0, i64 %k
  %x = load i64, ptr %p
  %s = load i64, ptr %sum
  %t = add i64 %s, %x
  store i64 %t, ptr %sum
  %n = add i64 %k, 1
  store i64 %n, ptr %i
  br label %loop
done:
  %r = load i64, ptr %sum
  call i32 (ptr, ...) @printf(ptr @fmt, i64 %r)
  ret i32 0
}
```

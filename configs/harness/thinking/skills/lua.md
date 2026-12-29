# Skill: solve a task with Lua 5.4

1. Tables start at index 1. Declare everything `local`. A function must be defined before the line that uses it.
2. `//` and `%` round down; `/` always gives a float, so use `//` for whole numbers. `~=` means not equal.
3. Subsets: a mask loop `for m = 0, (1 << n) - 1` with `(m >> (i - 1)) & 1`. Orders: a recursive function that swaps.
4. Compare percentages with integers: `passed * 100 >= need * total`.
5. Dates: `os.time{year=y, month=m, day=d, hour=12}` plus 86400 per day, `os.date("%Y-%m-%d", t)`, weekday with `os.date("*t", t).wday` (Sunday is 1). Print once with `print(answer)`; `math.tointeger(x)` removes `.0`.

```lua
local function permute(a, k, visit)
  if k > #a then visit(a) return end
  for i = k, #a do
    a[k], a[i] = a[i], a[k]
    permute(a, k + 1, visit)
    a[k], a[i] = a[i], a[k]
  end
end

local count = 0
permute({"a", "b", "c"}, 1, function(p)
  if p[1] ~= "a" then count = count + 1 end
end)
local t = os.time{year = 2024, month = 2, day = 28, hour = 12} + 2 * 86400
print(os.date("%Y-%m-%d", t), count)
```

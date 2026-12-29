# Skill: solve a task with Python

1. Copy every given number, name and rule into variables first. Do not simplify them by hand.
2. Prefer a plain search over a clever formula: `itertools.permutations`, `combinations`, `product`, or a loop over all candidates, then test every condition.
3. Stay exact: `int`, `fractions.Fraction`, `math.isqrt`. For algebra use `sympy` only if you are sure it is installed; otherwise search or use fractions.
4. `//` and `%` round toward minus infinity. Compare percentages by cross-multiplying integers.
5. Check the result with an `assert` on the original conditions, then print the bare value: no label, no brackets, no set or list around it.

```python
from datetime import date, timedelta
from fractions import Fraction
from itertools import permutations

orders = [p for p in permutations(["a", "b", "c"]) if p.index("a") < p.index("c")]
assert len(orders) == 3
day = date(2024, 2, 28) + timedelta(days=2)  # weekday(): Monday is 0
share = Fraction(3, 8) + Fraction(1, 8)
print(day.isoformat(), share)
```

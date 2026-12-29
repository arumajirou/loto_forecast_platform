# Skill: solve a task with Go

1. One file, `package main`, `func main`. An unused variable or import is an error: import only what you use.
2. Put the data into slices of structs. Convert types explicitly: `float64(n)`, `int64(n)`.
3. `/` and `%` on integers cut toward zero. For percentages compare `passed*100 >= need*total`. For exact fractions or large numbers use `math/big`.
4. Search all subsets with a bit mask `for m := 0; m < 1<<n; m++`, and all orders with a small recursive function.
5. Dates: `time.Date(y, time.Month(m), d, 0, 0, 0, 0, time.UTC)`, `.AddDate(0, 0, 1)`, `.Weekday()`, `.Format("2006-01-02")`. End with one `fmt.Println(answer)`.

```go
package main

import (
	"fmt"
	"time"
)

func permute(a []string, k int, visit func([]string)) {
	if k == len(a) {
		visit(a)
		return
	}
	for i := k; i < len(a); i++ {
		a[k], a[i] = a[i], a[k]
		permute(a, k+1, visit)
		a[k], a[i] = a[i], a[k]
	}
}

func main() {
	count := 0
	permute([]string{"a", "b", "c"}, 0, func(p []string) {
		if p[0] != "a" {
			count++
		}
	})
	day := time.Date(2024, time.Month(2), 28, 0, 0, 0, 0, time.UTC).AddDate(0, 0, 2)
	fmt.Println(day.Format("2006-01-02"), count)
}
```

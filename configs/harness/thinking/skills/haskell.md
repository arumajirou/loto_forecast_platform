# Skill: solve a task with Haskell (GHC, only its own packages)

1. Give every top-level value a type. Use `Integer` for numbers so that nothing overflows.
2. Search with list comprehensions, `permutations` and `subsequences` from `Data.List`: `[p | p <- permutations xs, ok p]`.
3. `div` and `mod` round down. Exact fractions: `Data.Ratio` with `%`. `length` returns `Int`; convert with `fromIntegral`.
4. Loops are `foldl'`, `iterate`, `until` or recursion. `Data.Map` (containers) and `Data.Time` (time) come with GHC.
5. Print a number with `print`, text with `putStrLn`; `print` puts quotes around text.

```haskell
import Data.List (elemIndex, permutations, subsequences)
import Data.Time.Calendar (addDays, fromGregorian)

before :: String -> String -> [String] -> Bool
before a b p = elemIndex a p < elemIndex b p

best :: Integer
best = maximum [sum (map snd s) | s <- subsequences items, sum (map fst s) <= 8]
  where
    items = [(3, 10), (4, 12), (5, 15)]

main :: IO ()
main = do
  let n = length (filter (before "a" "c") (permutations ["a", "b", "c"]))
  putStrLn (show (addDays 2 (fromGregorian 2024 2 28)) ++ " " ++ show n ++ " " ++ show best)
```

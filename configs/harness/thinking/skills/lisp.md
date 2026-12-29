# Skill: solve a task with Common Lisp (SBCL)

1. Count the parentheses. `defparameter` for data, `defun` for functions, `let*` for steps that use earlier ones.
2. Use `loop`: `(loop for x in xs when (test x) sum x)`, also `count`, `maximize`, `collect`, `thereis`, `always`.
3. `(floor a b)` rounds down and `(mod a b)` is its remainder. `/` on integers gives an exact fraction such as 3/8.
4. `position` finds the place of an item. Symbols print in capitals; use strings for names and compare them with `string=` or `:test #'equal`.
5. SBCL has no simple date functions: count days with a small helper. Print once with `(format t "~a~%" answer)`.

```lisp
(defun perms (xs)
  (if (null xs)
      (list nil)
      (loop for x in xs
            append (mapcar (lambda (p) (cons x p)) (perms (remove x xs :test #'equal :count 1))))))

(defun leap (y) (or (and (zerop (mod y 4)) (plusp (mod y 100))) (zerop (mod y 400))))
(defun month-days (y m)
  (case m (2 (if (leap y) 29 28)) ((4 6 9 11) 30) (t 31)))
(defun next-day (d)
  (destructuring-bind (y m k) d
    (cond ((< k (month-days y m)) (list y m (1+ k)))
          ((< m 12) (list y (1+ m) 1))
          (t (list (1+ y) 1 1)))))

(assert (equal (next-day '(2024 2 29)) '(2024 3 1)))
(let ((n (loop for p in (perms '("a" "b" "c"))
               count (< (position "a" p :test #'equal) (position "c" p :test #'equal)))))
  (format t "~a~%" n))
```

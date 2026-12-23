# DATA_CONTRACT

See README.md and VERIFICATION_REPORT.md for scope, run procedure and limitations.
Input: game.dates.csv: draw_no, ds, N1..Nk; dates unique ascending, draw_no contiguous ordinal, values within game support. Output key game/unique_id/ds within model/revision/window/pooling run; origin is preceding draw. No warm-up rows, last 50 draws excluded. Vector float32 finite; no y in output. Join on game/position/date, not just date or position. Never use same-row y in window.

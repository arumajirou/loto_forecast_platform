"""T-5045 (issue 484): only rolling_mean keeps window in its experiment identity."""

from __future__ import annotations

import numpy as np

from loto.kpi_lab.arms import point_forecast
from loto.kpi_lab.proposer import GridProposer, canonical_parameters

# Point methods that do not read window at all (ewm reads halflife, which the grid
# never sets). Default grid: 5 methods x 5 windows x 3 pools x 3 tops x 3 penalties
# x 1 selection = 675 combinations; window collapses for 4 methods (4 x 27) and
# stays for rolling_mean (5 x 27), so the deduplicated grid holds 108 + 135 = 243.
WINDOW_FREE = ("last", "mean", "median", "ewm", "drift")


def _identity(method: str, window: int) -> str:
    return canonical_parameters({"point_method": method, "window": window})


def test_identity_drops_window_for_methods_that_do_not_read_it() -> None:
    for method in WINDOW_FREE:
        assert _identity(method, 5) == _identity(method, 100), method


def test_identity_keeps_window_for_rolling_mean() -> None:
    assert _identity("rolling_mean", 5) != _identity("rolling_mean", 100)


def test_forecast_equality_matches_identity_equality() -> None:
    history = np.random.default_rng(0).integers(0, 10, size=(300, 3)).astype(float)
    for method in WINDOW_FREE:
        short = point_forecast(history, method=method, window=5)
        long = point_forecast(history, method=method, window=100)
        np.testing.assert_array_equal(short, long)
        assert _identity(method, 5) == _identity(method, 100), method
    short = point_forecast(history, method="rolling_mean", window=5)
    long = point_forecast(history, method="rolling_mean", window=100)
    assert not np.array_equal(short, long)
    assert _identity("rolling_mean", 5) != _identity("rolling_mean", 100)


def test_grid_gives_each_identity_once() -> None:
    proposer = GridProposer()
    first = proposer.propose(count=12)
    first_ids = [canonical_parameters(p.parameters) for p in first.proposals]
    assert len(first_ids) == 12
    assert len(set(first_ids)) == 12
    rest = proposer.propose(count=1000)
    all_ids = first_ids + [canonical_parameters(p.parameters) for p in rest.proposals]
    assert len(all_ids) == len(set(all_ids))
    assert len(all_ids) == 243

from collections.abc import Callable, Sequence

import numpy as np
import pandas as pd

from loto.evaluation.null_controls import Forecast, Forecaster
from loto.evaluation.raw_baselines import geometry_for_logical_game
from loto.probabilistic.integer_pmf import decode_hit_pm1, game_pmf_from_quantiles

QuantileModel = Callable[[Sequence[pd.DataFrame]], np.ndarray]


def quantile_forecaster(model: QuantileModel, game: str, levels: tuple[float, ...]) -> Forecaster:
    """Wrap a batch quantile model as a ``null_controls`` ``Forecaster``."""
    geometry = geometry_for_logical_game(game)
    key = geometry.key

    def forecaster(histories: Sequence[pd.DataFrame]) -> Forecast:
        quantiles = model(histories)
        n = len(histories)
        points = np.empty((n, geometry.positions), dtype=int)
        pmf = np.empty((n, geometry.positions, geometry.universe_size))
        for i in range(n):
            pmf[i] = game_pmf_from_quantiles(quantiles[i], levels, key)
            points[i] = decode_hit_pm1(pmf[i], key)
        return Forecast(points, pmf)

    return forecaster

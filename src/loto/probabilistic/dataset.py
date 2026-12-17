from __future__ import annotations

import csv
import hashlib
import io
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from loto.game.geometry import GameGeometry, geometry_for
from loto.probabilistic.config import stable_hash
from loto.probabilistic.contracts import TargetMode


@dataclass(frozen=True)
class DatasetBundle:
    game: str
    geometry: GameGeometry
    frame: pd.DataFrame
    values: np.ndarray
    draw_ids: tuple[str, ...]
    data_version: str
    feature_set_hash: str
    candidate_indicator: np.ndarray | None = None
    set_members: tuple[tuple[int, ...], ...] | None = None
    set_cardinality: int | None = None
    position_tokens: np.ndarray | None = None
    joint_tokens: tuple[str, ...] | None = None
    draw_order: np.ndarray | None = None
    draw_order_verified: bool = False

    @property
    def rows(self) -> int:
        return int(self.values.shape[0])


def _resolve_columns(frame: pd.DataFrame, geometry: GameGeometry) -> list[str]:
    candidates = [geometry.column_names()]
    if geometry.family != "digits":
        candidates.extend(
            [
                [f"N{i}" for i in range(1, geometry.positions + 1)],
                [f"number{i}" for i in range(1, geometry.positions + 1)],
            ]
        )
    else:
        candidates.extend(
            [
                [f"D{i}" for i in range(1, geometry.positions + 1)],
                [f"digit{i}" for i in range(1, geometry.positions + 1)],
                [f"n{i}" for i in range(1, geometry.positions + 1)],
            ]
        )
    lower_map = {str(col).lower(): str(col) for col in frame.columns}
    if len(lower_map) != len(frame.columns):
        raise ValueError("ambiguous case-insensitive column names")
    matches = {
        tuple(str(x) for x in resolved)
        for group in candidates
        if all(resolved := [lower_map.get(col.lower()) for col in group])
    }
    if len(matches) > 1:
        raise ValueError("ambiguous target column groups")
    if matches:
        return list(next(iter(matches)))
    numeric = [str(col) for col in frame.select_dtypes(include=["number"]).columns]
    ignored = {"draw_no", "draw", "round", "id", "year", "month", "day"}
    numeric = [col for col in numeric if col.lower() not in ignored]
    if len(numeric) == geometry.positions:
        return numeric
    if len(numeric) > geometry.positions:
        raise ValueError("ambiguous numeric target columns")
    raise ValueError(
        f"could not resolve {geometry.positions} target columns for {geometry.key}; "
        f"available={list(frame.columns)}"
    )


def _resolve_named_columns(frame: pd.DataFrame, names: Sequence[str]) -> list[str]:
    lower_map = {str(col).lower(): str(col) for col in frame.columns}
    if len(lower_map) != len(frame.columns):
        raise ValueError("ambiguous case-insensitive column names")
    resolved = [lower_map.get(str(name).lower()) for name in names]
    if not all(resolved):
        missing = [name for name, value in zip(names, resolved, strict=True) if value is None]
        raise ValueError(f"draw order columns are missing: {missing}")
    return [str(value) for value in resolved]


def _validated_integer_matrix(frame: pd.DataFrame, geometry: GameGeometry) -> np.ndarray:
    """Validate exact integer values and bounds before any integer conversion."""
    result = np.empty(frame.shape, dtype=int)
    for index, value in np.ndenumerate(frame.to_numpy(dtype=object)):
        if isinstance(value, (bool, np.bool_)) or not isinstance(
            value, (int, float, np.integer, np.floating, Decimal, str)
        ):
            raise ValueError(f"invalid result integer at {index}")
        if isinstance(value, str) and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value.strip()):
            raise ValueError(f"invalid result integer at {index}")
        try:
            number = Decimal(str(value).strip())
        except InvalidOperation as exc:
            raise ValueError(f"invalid result integer at {index}") from exc
        if (
            not number.is_finite()
            or not geometry.value_min <= number <= geometry.value_max
            or number != number.to_integral_value()
        ):
            raise ValueError(f"invalid result integer or value outside allowed range at {index}")
        result[index] = int(number)
    return result


def _candidate_indicator(values: np.ndarray, geometry: GameGeometry) -> np.ndarray:
    indicator = np.zeros((len(values), geometry.universe_size), dtype=np.int8)
    zero_based = values - geometry.value_min
    for row_index, row in enumerate(zero_based):
        indicator[row_index, row] = 1
    return indicator


def _validated_draw_order(
    frame: pd.DataFrame,
    *,
    columns: Sequence[str],
    values: np.ndarray,
    geometry: GameGeometry,
) -> np.ndarray:
    if geometry.family != "select":
        raise ValueError("draw order is only valid for select-family games")
    if len(columns) != geometry.positions:
        raise ValueError(f"draw order requires {geometry.positions} columns, got {len(columns)}")
    resolved = _resolve_named_columns(frame, columns)
    ordered = _validated_integer_matrix(frame[resolved], geometry)
    for index, (ordered_row, sorted_row) in enumerate(zip(ordered, values, strict=True)):
        if len(set(ordered_row.tolist())) != geometry.positions:
            raise ValueError(f"draw order row {index} contains duplicates")
        if any(value not in geometry.values for value in ordered_row):
            raise ValueError(f"draw order row {index} contains an out-of-range value")
        if set(ordered_row.tolist()) != set(sorted_row.tolist()):
            raise ValueError(f"draw order row {index} does not match the legal result set")
    return ordered


def load_dataset(
    path: str | Path,
    game: str,
    *,
    draw_order_columns: Sequence[str] | None = None,
    draw_order_verified: bool = False,
) -> DatasetBundle:
    source = Path(path)
    raw = source.read_bytes()
    if source.suffix.lower() in {".parquet", ".pq"}:
        frame = pd.read_parquet(io.BytesIO(raw))
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp932")
        header = next(csv.reader(io.StringIO(text)), [])
        if len({name.lower() for name in header}) != len(header):
            raise ValueError("ambiguous CSV column names")
        # Resolve legacy unnamed numeric columns using the original inferred schema,
        # but validate result and draw-order tokens before any numeric conversion.
        frame = pd.read_csv(io.StringIO(text))
        exact = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
        geometry = geometry_for(game)
        if frame.empty:
            raise ValueError("empty dataset")
        columns = _resolve_columns(frame, geometry)
        values = _validated_integer_matrix(exact[columns], geometry)
        frame[columns] = values
        if draw_order_columns is not None:
            ordered_values = _validated_draw_order(
                exact, columns=draw_order_columns, values=values, geometry=geometry
            )
            frame[_resolve_named_columns(frame, draw_order_columns)] = ordered_values
        # Keep leading zeros in identifiers without changing other columns' dtypes
        # or default missing-value semantics.
        id_names = {"draw_no", "draw", "round", "id"}
        for col in frame.columns:
            if str(col).lower() in id_names:
                frame[col] = exact[col].where(frame[col].notna())
    return bundle_from_frame(
        frame,
        game=game,
        data_version=f"sha256:{hashlib.sha256(raw).hexdigest()}",
        draw_order_columns=draw_order_columns,
        draw_order_verified=draw_order_verified,
    )


def bundle_from_frame(
    frame: pd.DataFrame,
    *,
    game: str,
    data_version: str | None = None,
    draw_order_columns: Sequence[str] | None = None,
    draw_order_verified: bool = False,
) -> DatasetBundle:
    geometry = geometry_for(game)
    if frame.empty:
        raise ValueError("empty dataset")
    columns = _resolve_columns(frame, geometry)
    target = frame[columns].copy()
    if target.isna().any().any():
        raise ValueError("target columns contain nulls")
    values = _validated_integer_matrix(target, geometry)
    for row in values:
        geometry.validate_outcome(row.tolist())

    if draw_order_verified and draw_order_columns is None:
        raise ValueError("draw_order_verified=true requires explicit draw_order_columns")
    draw_order = None
    if draw_order_columns is not None:
        draw_order = _validated_draw_order(
            frame,
            columns=draw_order_columns,
            values=values,
            geometry=geometry,
        )

    id_columns = [
        col for col in frame.columns if str(col).lower() in {"draw_no", "draw", "round", "id"}
    ]
    if len(id_columns) > 1:
        raise ValueError("ambiguous draw ID columns")
    if id_columns:
        ids = frame[id_columns[0]]
        if ids.isna().any():
            raise ValueError("missing draw ID")
        draw_ids = tuple(str(value).strip() for value in ids)
        if any(not value for value in draw_ids):
            raise ValueError("empty draw ID")
        if len(set(draw_ids)) != len(draw_ids):
            raise ValueError("duplicate draw ID")
    else:
        draw_ids = tuple(str(i + 1) for i in range(len(frame)))
    if data_version:
        version = data_version
    else:
        frame_hash = stable_hash(
            {
                "values": values.tolist(),
                "draw_ids": draw_ids,
                "draw_order": draw_order.tolist() if draw_order is not None else None,
                "draw_order_verified": draw_order_verified,
            }
        )
        version = f"{game}-frame-{frame_hash}"
    feature_set_hash = stable_hash({"columns": columns, "rows": len(frame), "game": game})
    normalized = frame.copy()
    normalized = normalized.rename(
        columns=dict(zip(columns, geometry.column_names(), strict=False))
    )

    for index, name in enumerate(geometry.column_names()):
        normalized[name] = values[:, index]

    candidate_indicator = None
    set_members = None
    set_cardinality = None
    position_tokens = None
    joint_tokens = None
    if geometry.family == "select":
        candidate_indicator = _candidate_indicator(values, geometry)
        set_members = tuple(tuple(int(item) for item in row) for row in values)
        set_cardinality = geometry.positions
    elif geometry.family == "digits":
        position_tokens = values.copy()
        joint_tokens = tuple("".join(str(int(item)) for item in row) for row in values)

    return DatasetBundle(
        game=game,
        geometry=geometry,
        frame=normalized,
        values=values,
        draw_ids=draw_ids,
        data_version=version,
        feature_set_hash=feature_set_hash,
        candidate_indicator=candidate_indicator,
        set_members=set_members,
        set_cardinality=set_cardinality,
        position_tokens=position_tokens,
        joint_tokens=joint_tokens,
        draw_order=draw_order,
        draw_order_verified=bool(draw_order is not None and draw_order_verified),
    )


def synthetic_dataset(game: str, *, rows: int = 240, seed: int = 42) -> DatasetBundle:
    geometry = geometry_for(game)
    rng = np.random.default_rng(seed)
    output: list[dict[str, Any]] = []
    # A weak, non-stationary signal is deliberate: smoke tests must exercise dynamic models
    # without pretending that the signal represents a real lottery mechanism.
    phase = rng.uniform(0.0, 2 * np.pi, size=geometry.positions)
    for index in range(rows):
        if geometry.family == "sections":
            vals = [int(rng.choice(geometry.slot_values(i))) for i in range(geometry.positions)]
        elif geometry.family == "digits":
            vals = []
            for position in range(geometry.positions):
                base = int(round(4.5 + 1.25 * np.sin(index / 19.0 + phase[position])))
                value = int(np.clip(base + rng.integers(-3, 4), 0, 9))
                vals.append(value)
        else:
            scores = rng.normal(0.0, 1.0, size=geometry.universe_size)
            seasonal = np.sin(index / 23.0 + np.arange(geometry.universe_size) / 7.0)
            scores += 0.12 * seasonal
            chosen = np.argpartition(scores, -geometry.positions)[-geometry.positions :]
            vals = sorted((chosen + geometry.value_min).tolist())
        output.append(
            {"draw_no": index + 1, **dict(zip(geometry.column_names(), vals, strict=False))}
        )
    return bundle_from_frame(
        pd.DataFrame(output), game=game, data_version=f"{game}-synthetic-{rows}-seed{seed}"
    )


def task_arrays(bundle: DatasetBundle, target_mode: str) -> tuple[np.ndarray, int]:
    geometry = bundle.geometry
    zero_based = bundle.values - geometry.value_min
    if target_mode in {
        "digit_categorical",
        "digit_ordinal",
        "select_position_categorical",
        "select_position_ordinal",
        "select_position_inclusion",
        TargetMode.CATEGORICAL_CONTEXT,
        TargetMode.DYNAMIC_MULTINOMIAL,
        TargetMode.JOINT_DISCRETE_COPULA,
        TargetMode.ONLINE_CHANGEPOINT,
    }:
        if (
            target_mode
            in {
                TargetMode.CATEGORICAL_CONTEXT,
                TargetMode.JOINT_DISCRETE_COPULA,
            }
            and geometry.family != "digits"
        ):
            raise ValueError(f"{target_mode} requires a digits-family game")
        return zero_based, geometry.universe_size
    if target_mode == TargetMode.FIXED_CARDINALITY_SUBSET:
        if geometry.family != "select" or bundle.candidate_indicator is None:
            raise ValueError("fixed_cardinality_subset requires a select-family game")
        return bundle.candidate_indicator.copy(), geometry.universe_size
    if target_mode == TargetMode.ORDERED_WITHOUT_REPLACEMENT:
        if not bundle.draw_order_verified or bundle.draw_order is None:
            raise ValueError("ordered_without_replacement requires verified draw order")
        return bundle.draw_order - geometry.value_min, geometry.universe_size
    if target_mode in {"select_candidate_inclusion", "window_count"}:
        incidence = np.zeros((bundle.rows, geometry.universe_size), dtype=int)
        if geometry.family == "select":
            for index, row in enumerate(zero_based):
                incidence[index, row] = 1
        else:
            for index, row in enumerate(zero_based):
                incidence[index] = np.bincount(row, minlength=geometry.universe_size)
        return incidence, geometry.universe_size
    if target_mode in {"calibration", "ensemble", "decision"}:
        return zero_based, geometry.universe_size
    raise ValueError(f"unsupported target_mode: {target_mode}")

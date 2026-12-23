from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Availability(StrEnum):
    HISTORICAL = "historical"
    FUTURE_KNOWN = "future_known"
    STATIC = "static"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True, slots=True)
class FeatureSpec:
    name: str
    dtype: str
    availability: Availability
    source: str
    description: str = ""
    required: bool = False
    version: str = "legacy"
    fit_required: bool = False
    available_at_rule: str = "unspecified"
    dependencies: tuple[str, ...] = ()
    shape: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.source.strip() or not self.version.strip():
            raise ValueError("feature identity must be nonempty")
        if any(type(size) is not int or size < 1 for size in self.shape):
            raise ValueError("invalid feature shape")
        if self.name in self.dependencies or len(set(self.dependencies)) != len(self.dependencies):
            raise ValueError("invalid feature dependencies")

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "dtype": self.dtype,
            "availability": self.availability.value,
            "source": self.source,
            "description": self.description,
            "required": self.required,
            "version": self.version,
            "fit_required": self.fit_required,
            "available_at_rule": self.available_at_rule,
            "dependencies": list(self.dependencies),
            "shape": list(self.shape),
        }

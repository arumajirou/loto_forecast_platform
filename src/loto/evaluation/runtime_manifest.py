"""Fixed identity for a single development-only forecast execution."""

from __future__ import annotations

import re
from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator, model_validator

from loto.evaluation.protocol_v2 import (
    EvaluationProtocolV2,
    IdentityRef,
    StrictModel,
    canonical_sha256,
)
from loto.game.geometry import geometry_for


class RuntimeManifest(StrictModel):
    schema_version: Literal["1.0.0"] = "1.0.0"
    run_id: str = Field(default_factory=lambda: uuid4().hex)
    game: str
    series_id: str = Field(min_length=1, max_length=256)
    model_id: str = Field(min_length=1, max_length=256)
    model_revision: str
    dataset: IdentityRef
    protocol_hash: str
    feature_hash: str
    environment_hash: str
    parameter_hash: str
    git_commit: str
    mode: Literal["univariate", "univariate_exogenous"]
    fold_id: str = Field(min_length=1, max_length=256)
    seed: int
    train_start: int = Field(ge=0)
    train_end: int = Field(ge=1)
    test_start: int = Field(ge=1)
    horizon: int = Field(ge=1)
    development_rows: int = Field(ge=2)
    device: str
    cpu_count: int = Field(ge=1, le=8)
    gpu_count: int = Field(ge=0, le=1)
    wall_time_seconds: int = Field(ge=1, le=7200)

    @field_validator("run_id")
    @classmethod
    def validate_run_id(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{32}", value):
            raise ValueError("invalid run identity")
        return value

    @field_validator("protocol_hash", "feature_hash", "environment_hash", "parameter_hash")
    @classmethod
    def validate_digest(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{64}", value):
            raise ValueError("invalid SHA-256")
        return value

    @field_validator("model_revision", "git_commit")
    @classmethod
    def validate_revision(cls, value: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ValueError("fixed commit revision required")
        return value

    @model_validator(mode="after")
    def validate_execution(self) -> RuntimeManifest:
        geometry_for(self.game)
        if any(not value.strip() for value in (self.series_id, self.model_id, self.fold_id)):
            raise ValueError("empty execution identity")
        if not self.train_start < self.train_end <= self.test_start:
            raise ValueError("invalid chronological split")
        if self.test_start + self.horizon > self.development_rows:
            raise ValueError("protected evaluation boundary exceeded")
        if self.device == "cpu":
            if self.gpu_count != 0:
                raise ValueError("CPU execution cannot request GPU")
        elif not re.fullmatch(r"cuda:[0-9]+", self.device) or self.gpu_count != 1:
            raise ValueError("explicit CUDA device and exclusive GPU required")
        return self

    @property
    def manifest_hash(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))

    @property
    def execution_hash(self) -> str:
        return canonical_sha256(self.model_dump(mode="json", exclude={"run_id"}))

    def assert_protocol(self, protocol: EvaluationProtocolV2) -> None:
        """Bind this execution to the existing formal protocol, not a replacement."""
        if (
            self.protocol_hash != protocol.protocol_hash
            or self.dataset != protocol.data_snapshot
            or self.feature_hash != protocol.feature_manifest.sha256
            or self.git_commit != protocol.git_commit
            or self.game != protocol.game_geometry.game
            or self.seed not in protocol.seed_inventory
        ):
            raise ValueError("execution protocol mismatch")
        resources = protocol.resource_budget
        if (
            self.cpu_count > resources.cpu_count
            or self.gpu_count > resources.gpu_count
            or self.wall_time_seconds > resources.wall_time_seconds
        ):
            raise ValueError("execution exceeds protocol resource budget")

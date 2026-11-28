"""Building blocks of the trip-log data pipeline.

Every stage is a subclass of PipelineStage and overrides process().
PipelineStage.run() is the same for all stages: it times the stage,
catches errors, and writes one line to the run log (template method pattern).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field


class PipelineError(Exception):
    """Base class for every pipeline problem."""


class StageFailed(PipelineError):
    """A whole stage could not finish, so the run stops."""

    def __init__(self, stage: str, reason: str):
        super().__init__(f"{stage} failed: {reason}")
        self.stage = stage
        self.reason = reason


class RowRejected(PipelineError):
    """One row is bad. The row is set aside and the run continues."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Row:
    """One trip line from a CSV file, plus where it came from."""

    data: dict
    source_file: str
    line_no: int


@dataclass
class PipelineContext:
    """Everything the stages share while a run is in progress."""

    rows: list = field(default_factory=list)
    rejects: list = field(default_factory=list)  # (Row, reason)
    files: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    log: list = field(default_factory=list)       # one dict per stage
    report: dict = field(default_factory=dict)

    def reject(self, row: Row, reason: str) -> None:
        self.rejects.append((row, reason))


class PipelineStage:
    name = "Stage"
    description = ""

    def process(self, ctx: PipelineContext) -> None:  # pragma: no cover - overridden
        raise NotImplementedError("Each stage must override process()")

    def run(self, ctx: PipelineContext) -> PipelineContext:
        rows_in = len(ctx.rows)
        started = time.perf_counter()
        try:
            self.process(ctx)
        except PipelineError:
            raise
        except Exception as exc:  # any unexpected error stops the run with a clear message
            raise StageFailed(self.name, str(exc)) from exc
        ctx.log.append({
            "stage": self.name,
            "rows_in": rows_in,
            "rows_out": len(ctx.rows),
            "ms": round((time.perf_counter() - started) * 1000, 1),
        })
        return ctx

    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} {self.name!r}>"


class Pipeline:
    """Runs stages in order. The same context object flows through all of them."""

    def __init__(self, stages: list[PipelineStage]):
        if not stages:
            raise ValueError("A pipeline needs at least one stage")
        self.stages = stages

    def run(self, ctx: PipelineContext | None = None) -> PipelineContext:
        ctx = ctx or PipelineContext()
        for stage in self.stages:
            stage.run(ctx)
        return ctx

    def __len__(self) -> int:
        return len(self.stages)

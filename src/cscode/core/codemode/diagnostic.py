"""Diagnostics for Code Mode (design §3.4).

Aligned with the reference ``Diagnostic``: a stable ``kind``, a message, an optional
source location and suggestions for the model. Program failure is data, not an
exception: the ``execute`` tool returns it to the model.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class DiagnosticKind(StrEnum):
    """Stable categories produced by parse, language, tool, limit and truncation failures."""

    PARSE_ERROR = "ParseError"
    UNSUPPORTED_SYNTAX = "UnsupportedSyntax"
    UNKNOWN_TOOL = "UnknownTool"
    INVALID_TOOL_INPUT = "InvalidToolInput"
    INVALID_TOOL_OUTPUT = "InvalidToolOutput"
    INVALID_DATA_VALUE = "InvalidDataValue"
    TOOL_CALL_LIMIT_EXCEEDED = "ToolCallLimitExceeded"
    TIMEOUT_EXCEEDED = "TimeoutExceeded"
    STEP_LIMIT_EXCEEDED = "StepLimitExceeded"
    CALL_DEPTH_EXCEEDED = "CallDepthExceeded"
    TOOL_FAILURE = "ToolFailure"
    EXECUTION_FAILURE = "ExecutionFailure"
    TRUNCATED = "Truncated"
    INTERNAL_ERROR = "InternalError"


@dataclass(frozen=True, slots=True)
class Location:
    """A 1-based position in the script."""

    line: int
    column: int


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A failure or warning that is safe to return across the tool boundary."""

    kind: DiagnosticKind
    message: str
    location: Location | None = None
    suggestions: tuple[str, ...] = ()


class DiagnosticError(Exception):
    """A script-catchable error that already knows how to describe itself if it escapes.

    Uncaught, it becomes the run's failure with its own ``kind`` and the line it surfaced at.
    """

    diagnostic: Diagnostic

    def __init__(self, diagnostic: Diagnostic) -> None:
        super().__init__(diagnostic.message)
        self.diagnostic = diagnostic

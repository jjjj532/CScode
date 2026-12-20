"""Code Mode's four budgets (design §3.4): active time, tool calls, evaluation steps, output.

The reference library sets no default for any of them and its host sets only output
bytes (32 KiB); CScode's defaults are in :class:`Limits`.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

from cscode.core.codemode.diagnostic import Diagnostic, DiagnosticKind

CLOCK_INTERVAL: Final = 1024
"""Steps between two reads of the clock: often enough to stop a loop that never awaits,
rare enough to go unnoticed."""

_LIMIT_FIELDS: Final = ("timeout_ms", "max_tool_calls", "max_steps", "max_output_bytes")

_TRUNCATED_HINT: Final = "Print less, or select the part you need before returning it."


@dataclass(frozen=True, slots=True)
class Limits:
    """What one run may use. Every field is a positive integer.

    Attributes:
        timeout_ms: Wall-clock time from the start of the run, awaiting tools included.
        max_tool_calls: Tool calls admitted during the run.
        max_steps: Statements and expressions evaluated, plus one step per item a bulk
            operation produces (a list, a string, a dict), which bounds memory with it.
        max_output_bytes: UTF-8 bytes kept from the result and the logs together.
    """

    timeout_ms: int = 120_000
    max_tool_calls: int = 100
    max_steps: int = 1_000_000
    max_output_bytes: int = 32 * 1024

    def __post_init__(self) -> None:
        for name in _LIMIT_FIELDS:
            value = getattr(self, name)
            # `type is int`, not isinstance: a bool is an int, and True ms is not a limit.
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer, not {value!r}")


def timeout_diagnostic(limits: Limits) -> Diagnostic:
    seconds = f"{limits.timeout_ms / 1000:g}"
    return Diagnostic(
        DiagnosticKind.TIMEOUT_EXCEEDED,
        f"Script exceeded its time limit of {seconds} second(s).",
        suggestions=("Call fewer or faster tools, or split the work across scripts.",),
    )


class BudgetExceeded(BaseException):
    """A budget ran out and the run is over.

    Derived from ``BaseException`` on purpose: nothing a script writes, and no
    ``except Exception`` in the code around it, may swallow it.
    """

    diagnostic: Diagnostic

    def __init__(self, diagnostic: Diagnostic) -> None:
        super().__init__(diagnostic.message)
        self.diagnostic = diagnostic


class Budget:
    """The counters of one run, shared by everything the run starts concurrently."""

    __slots__ = ("deadline", "limits", "steps", "tool_calls", "_clock")

    def __init__(self, limits: Limits, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.limits = limits
        self.steps = 0
        self.tool_calls: list[str] = []
        """Names of the tool calls admitted, in order."""
        self._clock = clock
        self.deadline = clock() + limits.timeout_ms / 1000

    def step(self, count: int = 1) -> None:
        """Charge ``count`` steps; a loop that never awaits is stopped here."""
        before = self.steps
        self.steps = before + count
        if self.steps > self.limits.max_steps:
            raise BudgetExceeded(
                Diagnostic(
                    DiagnosticKind.STEP_LIMIT_EXCEEDED,
                    f"Script exceeded its step limit of {self.limits.max_steps}.",
                    suggestions=("Filter and sort with tools instead of looping over every item.",),
                )
            )
        if before // CLOCK_INTERVAL != self.steps // CLOCK_INTERVAL:
            self.check_clock()

    def check_clock(self) -> None:
        """Read the clock; the wall-clock limit is enforced here between awaits."""
        if self._clock() > self.deadline:
            raise BudgetExceeded(timeout_diagnostic(self.limits))

    def admit_tool_call(self, name: str) -> None:
        """Record one tool call, or refuse it once the run has used its allowance."""
        if len(self.tool_calls) >= self.limits.max_tool_calls:
            raise BudgetExceeded(
                Diagnostic(
                    DiagnosticKind.TOOL_CALL_LIMIT_EXCEEDED,
                    f"Script exceeded its tool-call limit of {self.limits.max_tool_calls}.",
                    suggestions=("Split the work across several scripts.",),
                )
            )
        self.tool_calls.append(name)


@dataclass(frozen=True, slots=True)
class Output:
    """A run's output after the byte budget was applied."""

    text: str
    logs: tuple[str, ...]
    truncated: bool = False
    warnings: tuple[Diagnostic, ...] = ()


def fit_output(text: str, logs: Sequence[str], max_bytes: int) -> Output:
    """Fit the result and the logs into ``max_bytes`` UTF-8 bytes.

    The result keeps its head and the logs take what is left, in order. Cuts land on a
    character boundary; anything cut or dropped is reported as a ``Truncated`` warning.
    """
    truncated = False
    size = len(text.encode())
    if size > max_bytes:
        text = _cut(text, max_bytes)
        size = len(text.encode())
        truncated = True

    kept: list[str] = []
    remaining = max_bytes - size
    for line in logs:
        line_size = len(line.encode())
        if line_size > remaining:
            # An empty line always fits, so getting here means output is being lost.
            if remaining > 0:
                kept.append(_cut(line, remaining))
            truncated = True
            break
        kept.append(line)
        remaining -= line_size
    warnings: tuple[Diagnostic, ...] = ()
    if truncated:
        notice = Diagnostic(
            DiagnosticKind.TRUNCATED,
            f"Output was truncated to {max_bytes} bytes.",
            suggestions=(_TRUNCATED_HINT,),
        )
        warnings = (notice,)
    return Output(text, tuple(kept), truncated, warnings)


def _cut(text: str, max_bytes: int) -> str:
    return text.encode()[:max_bytes].decode("utf-8", errors="ignore")

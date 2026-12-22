"""Code Mode limits: the four budgets and what happens when one runs out (design §3.4)."""

import pytest

from cscode.core.codemode.diagnostic import DiagnosticKind
from cscode.core.codemode.limits import Budget, BudgetExceeded, Limits, fit_output

# ─── Limits ────────────────────────────────────────────────────────


def test_defaults_are_the_designed_ones() -> None:
    assert Limits() == Limits(
        timeout_ms=120_000, max_tool_calls=100, max_steps=1_000_000, max_output_bytes=32 * 1024
    )


@pytest.mark.parametrize("field", ["timeout_ms", "max_tool_calls", "max_steps", "max_output_bytes"])
@pytest.mark.parametrize("bad", [0, -1, 1.5, "5", True, None])
def test_a_limit_must_be_a_positive_integer(field: str, bad: object) -> None:
    with pytest.raises(ValueError) as excinfo:
        Limits(**{field: bad})

    assert field in str(excinfo.value)


# ─── Budget ────────────────────────────────────────────────────────


def test_a_budget_stops_the_run_only_the_runtime_can_stop() -> None:
    assert issubclass(BudgetExceeded, BaseException)
    assert not issubclass(BudgetExceeded, Exception), (
        "a script's `except Exception` must not catch it"
    )


def test_steps_past_the_limit_are_refused_with_the_count() -> None:
    budget = Budget(Limits(max_steps=3))
    for _ in range(3):
        budget.step()

    with pytest.raises(BudgetExceeded) as excinfo:
        budget.step()

    assert excinfo.value.diagnostic.kind == DiagnosticKind.STEP_LIMIT_EXCEEDED
    assert "3" in excinfo.value.diagnostic.message


def test_a_bulk_result_is_charged_in_one_go() -> None:
    budget = Budget(Limits(max_steps=10))

    budget.step(9)
    with pytest.raises(BudgetExceeded):
        budget.step(2)


def test_tool_calls_past_the_limit_are_refused_and_recorded_in_order() -> None:
    budget = Budget(Limits(max_tool_calls=2))

    budget.admit_tool_call("read")
    budget.admit_tool_call("bash")
    with pytest.raises(BudgetExceeded) as excinfo:
        budget.admit_tool_call("read")

    assert excinfo.value.diagnostic.kind == DiagnosticKind.TOOL_CALL_LIMIT_EXCEEDED
    assert budget.tool_calls == ["read", "bash"], "the refused call is not recorded"


def test_the_clock_is_read_at_every_step() -> None:
    # A step on large data can take a while; the time limit has to hold right after it,
    # not a thousand steps later.
    now = [100.0]
    budget = Budget(Limits(timeout_ms=1000), clock=lambda: now[0])
    now[0] = 101.5  # already past the deadline

    with pytest.raises(BudgetExceeded) as excinfo:
        budget.step()

    assert excinfo.value.diagnostic.kind == DiagnosticKind.TIMEOUT_EXCEEDED
    assert "1 second" in excinfo.value.diagnostic.message


def test_one_slow_step_is_the_most_the_limit_can_be_overrun_by() -> None:
    # Every read of the clock advances it by a fifth of the limit: five steps fit, not 1024.
    now = [0.0]

    def ticking() -> float:
        now[0] += 0.2
        return now[0]

    budget = Budget(Limits(timeout_ms=1000, max_steps=10**9), clock=ticking)
    for _ in range(5):
        budget.step()

    with pytest.raises(BudgetExceeded) as excinfo:
        budget.step()

    assert excinfo.value.diagnostic.kind == DiagnosticKind.TIMEOUT_EXCEEDED


def test_a_charged_bulk_result_reads_the_clock_too() -> None:
    now = [0.0]
    budget = Budget(Limits(timeout_ms=1000, max_steps=10**9), clock=lambda: now[0])
    now[0] = 5.0

    with pytest.raises(BudgetExceeded):
        budget.step(5000)


# ─── Output budget ─────────────────────────────────────────────────


def test_output_that_fits_is_returned_unchanged() -> None:
    out = fit_output('{"a":1}', ["log line\n"], 64)

    assert (out.text, out.logs, out.truncated, out.warnings) == (
        '{"a":1}',
        ("log line\n",),
        False,
        (),
    )


def test_logs_are_cut_before_the_result() -> None:
    out = fit_output("r" * 900, ["l" * 150, "second line"], 1000)

    assert out.text == "r" * 900
    assert out.truncated
    assert "".join(out.logs).startswith("l" * 100)
    assert len("".join(out.logs).encode()) == 100
    assert out.warnings[0].kind == DiagnosticKind.TRUNCATED


def test_a_result_over_the_budget_is_cut_to_the_budget() -> None:
    out = fit_output("r" * 5000, ["x"], 1024)

    assert out.truncated
    assert len(out.text.encode()) <= 1024
    assert out.logs == ()
    assert out.warnings[0].kind == DiagnosticKind.TRUNCATED


def test_cutting_happens_on_a_character_boundary() -> None:
    out = fit_output("é" * 200, [], 257)

    assert out.truncated
    assert len(out.text.encode()) <= 257
    assert out.text == "é" * 128, "256 bytes: never half a character"


def test_nothing_is_lost_silently_when_logs_are_dropped_whole() -> None:
    out = fit_output("x" * 100, ["first" * 10, "second" * 10], 110)

    assert "".join(out.logs).startswith("first" * 2)
    assert "second" not in "".join(out.logs)
    assert out.truncated

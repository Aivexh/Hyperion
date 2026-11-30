"""Structured tool execution: every tool call yields a ToolResult with an honest status.

Callers (TaskAgent, evaluator, API) must look at ``result.ok`` — never at the
text — to decide whether a tool worked.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Callable, Dict, List, Optional

from app.hyperagent import tools as legacy
from app.hyperagent.search import search_web
from app.hyperagent.timeutil import current_time_text

TOOL_TIMEOUT_SECONDS = 15.0
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="tool")


class ToolStatus(str, Enum):
    OK = "ok"
    ERROR = "error"
    INVALID_INPUT = "invalid_input"
    UNAVAILABLE = "unavailable"
    TIMEOUT = "timeout"


@dataclass
class ToolResult:
    tool: str
    status: ToolStatus
    output: str = ""
    error: Optional[str] = None
    duration_ms: int = 0
    detail: Optional[str] = None  # provider-level status, e.g. search "empty"

    @property
    def ok(self) -> bool:
        return self.status == ToolStatus.OK

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        d["ok"] = self.ok
        return d


# --- individual structured tools -------------------------------------------------

def _t_calculator(inp: str) -> ToolResult:
    out = legacy.calculator(inp)
    if out.startswith("Calculator Result:"):
        return ToolResult("calculator", ToolStatus.OK, out)
    return ToolResult("calculator", ToolStatus.ERROR, error=out)


def _t_current_time(inp: str) -> ToolResult:
    try:
        return ToolResult("current_time", ToolStatus.OK, current_time_text(inp or None))
    except ValueError as exc:
        return ToolResult("current_time", ToolStatus.INVALID_INPUT, error=str(exc))


def _t_web_search(inp: str) -> ToolResult:
    res = search_web(inp)
    if res.ok:
        return ToolResult("web_search", ToolStatus.OK, res.render(inp), detail=res.status.value)
    status = ToolStatus.TIMEOUT if res.status.value == "timeout" else ToolStatus.UNAVAILABLE
    return ToolResult("web_search", status, error=res.error, detail=res.status.value)


def _t_python(inp: str) -> ToolResult:
    if not inp or not inp.strip():
        return ToolResult("python_interpreter", ToolStatus.INVALID_INPUT, error="No code was provided.")
    return ToolResult(
        "python_interpreter", ToolStatus.UNAVAILABLE,
        error="Python execution is disabled: this deployment has no isolated sandbox.",
    )


def _t_data(inp: str) -> ToolResult:
    out = legacy.data_analyzer(inp)
    if out.startswith("Data Analysis Results"):
        return ToolResult("data_analyzer", ToolStatus.OK, out)
    status = ToolStatus.INVALID_INPUT if "Unavailable" in out or "No input" in out else ToolStatus.ERROR
    return ToolResult("data_analyzer", status, error=out)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    category: str
    fn: Callable[[str], ToolResult]
    available: bool
    unavailable_reason: Optional[str] = None
    example_input: str = ""


REGISTRY: Dict[str, ToolSpec] = {
    s.name: s
    for s in [
        ToolSpec("calculator", "Safe arithmetic (AST-whitelisted): + - * / ** %, 'N% of M', sqrt().",
                 "compute", _t_calculator, True, example_input="25% of 200"),
        ToolSpec("current_time", "Current date/time for an IANA timezone or common city name (default Asia/Kolkata).",
                 "utility", _t_current_time, True, example_input="Asia/Kolkata"),
        ToolSpec("web_search", "Encyclopedic lookup via the DuckDuckGo Instant Answer API. Not a full web/news search; "
                 "frequently throttled (HTTP 202).", "retrieval", _t_web_search, True, example_input="Alan Turing"),
        ToolSpec("data_analyzer", "Basic statistics over numbers found in the input text (not CSV/DataFrame analysis).",
                 "compute", _t_data, True, example_input="12, 15, 11, 19"),
        ToolSpec("python_interpreter", "Python code execution.", "compute", _t_python, False,
                 "Disabled until an isolated sandbox exists.", example_input="print(1+1)"),
    ]
}


def describe_tools() -> List[dict]:
    return [
        {"name": s.name, "description": s.description, "category": s.category,
         "available": s.available, "unavailable_reason": s.unavailable_reason,
         "example_input": s.example_input}
        for s in REGISTRY.values()
    ]


def run_tool(name: str, tool_input: str, timeout: float = TOOL_TIMEOUT_SECONDS) -> ToolResult:
    """Run one tool. Unknown tools are an ERROR — never silently replaced by another tool."""
    spec = REGISTRY.get(name)
    if spec is None:
        return ToolResult(name, ToolStatus.ERROR, error=f"Unknown tool '{name}'.")
    start = time.perf_counter()
    future = _POOL.submit(spec.fn, tool_input)
    try:
        result = future.result(timeout=timeout)
    except FutureTimeout:
        result = ToolResult(name, ToolStatus.TIMEOUT, error=f"Tool timed out after {timeout:.0f}s.")
    except Exception as exc:  # noqa: BLE001
        result = ToolResult(name, ToolStatus.ERROR, error=f"Tool crashed: {type(exc).__name__}")
    result.duration_ms = int((time.perf_counter() - start) * 1000)
    return result

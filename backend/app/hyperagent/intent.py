"""Deterministic intent classification for the TaskAgent.

The classifier decides *what kind of request this is* and which tool (if any)
should run. It never defaults to web search: requests that need language-model
knowledge (general questions, explanations, code writing) get ``tool=None`` and
are answered by an LLM if one is configured, or fail honestly if not.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from enum import Enum
from typing import Optional

from app.hyperagent.timeutil import DEFAULT_TIMEZONE, extract_timezone_phrase


class Intent(str, Enum):
    GREETING = "greeting"
    SMALLTALK = "smalltalk"
    DATETIME = "datetime"
    MATH = "math"
    PYTHON_EXEC = "python_exec"
    PROGRAMMING = "programming"
    DATA_ANALYSIS = "data_analysis"
    WEB_RESEARCH = "web_research"
    GENERAL = "general"


@dataclass(frozen=True)
class IntentResult:
    intent: Intent
    tool: Optional[str]      # None => no tool; answer directly (LLM or canned)
    tool_input: str
    confidence: float
    reason: str

    def to_dict(self) -> dict:
        d = asdict(self)
        d["intent"] = self.intent.value
        return d


_GREETING = re.compile(
    r"^\s*(?:hi+|hey+|hello+|helo+|hola|yo|sup|namaste|howdy|"
    r"good\s+(?:morning|afternoon|evening|night)|"
    r"hi\s+there|hello\s+there|hey\s+there)(?:\s+(?:there|hyperion|agent))?\s*[!.,?]*\s*$",
    re.I,
)
_SMALLTALK = re.compile(
    r"^\s*(?:how\s+are\s+you|how'?s\s+it\s+going|what'?s\s+up|"
    r"thanks?(?:\s+you)?|thank\s+you|ok(?:ay)?|cool|nice|bye|goodbye|"
    r"who\s+are\s+you|what\s+can\s+you\s+do)\s*[!.,?]*\s*$",
    re.I,
)

# "what is the time" but NOT "what is the time complexity of ..."
_DATETIME = [
    re.compile(r"\bwhat(?:'s|\s+is)?\s+the\s+(?:current\s+)?(?:time|date)\b(?!\s+complexity)", re.I),
    re.compile(r"\bwhat\s+time\s+is\s+it\b", re.I),
    re.compile(r"\bcurrent\s+(?:time|date)\b(?!\s+complexity)", re.I),
    re.compile(r"\b(?:time|date)\s+(?:right\s+)?now\b", re.I),
    re.compile(r"\btoday'?s\s+date\b", re.I),
    re.compile(r"\bwhat\s+day\s+is\s+(?:it|today)\b", re.I),
    re.compile(r"^\s*(?:the\s+)?time\s+in\s+\S+", re.I),
    re.compile(r"\btime\s+in\s+[a-z_/ ]+\s*\??$", re.I),
]

_CALC_WORDS = re.compile(r"\b(?:calculate|compute|evaluate|solve|percent|percentage|sqrt)\b|%", re.I)
_OPERATOR = re.compile(r"[+\-*/^×÷]|\bplus\b|\bminus\b|\btimes\b|\bmultiplied by\b|\bdivided by\b", re.I)

_RUN_CODE = re.compile(r"```|\b(?:run|execute)\b.{0,40}\b(?:code|script|program|python)\b", re.I)
_PROGRAMMING = re.compile(
    r"\b(?:python|java|javascript|typescript|c\+\+|golang|rust|sql|code|coding|program|programme|"
    r"function|algorithm|script|regex|binary\s+search|sorting|recursion|data\s+structure|"
    r"fibonacci|compile|debug|implement)\b",
    re.I,
)
_DATA = re.compile(r"\b(?:analy[sz]e|mean|average|median|std|standard\s+deviation|variance|trend|min|max)\b", re.I)
_NUMBER = re.compile(r"(?<![\w.])[-+]?(?:\d+(?:\.\d+)?|\.\d+)")
_RESEARCH = re.compile(
    r"\b(?:research|latest|recent|recently|news|search\s+(?:for|the\s+web)|look\s+up|"
    r"current\s+events|what\s+happened|this\s+week|this\s+month|today'?s\s+news|"
    r"developments?\s+in|state\s+of\s+the\s+art)\b",
    re.I,
)


def _math_expression(text: str) -> Optional[str]:
    """Return a normalised arithmetic expression if the text is one, else None."""
    from app.hyperagent.tools import _normalize_expression  # local: avoids import cycle

    try:
        expr = _normalize_expression(text)
    except ValueError:
        return None
    if not any(ch.isdigit() for ch in expr):
        return None
    return expr


def classify_intent(query: str) -> IntentResult:
    q = (query or "").strip()
    if not q:
        return IntentResult(Intent.GENERAL, None, "", 0.0, "empty query")

    if _GREETING.match(q):
        return IntentResult(Intent.GREETING, None, q, 0.99, "matched greeting pattern")
    if _SMALLTALK.match(q):
        return IntentResult(Intent.SMALLTALK, None, q, 0.95, "matched small-talk pattern")

    if any(p.search(q) for p in _DATETIME):
        tz = extract_timezone_phrase(q) or DEFAULT_TIMEZONE
        return IntentResult(Intent.DATETIME, "current_time", tz, 0.95, "asks for current time/date")

    if _RUN_CODE.search(q):
        return IntentResult(Intent.PYTHON_EXEC, "python_interpreter", q, 0.9, "asks to run code")

    # Math: explicit calc words or an operator, AND the text reduces to arithmetic.
    if _CALC_WORDS.search(q) or _OPERATOR.search(q):
        expr = _math_expression(q)
        if expr is not None:
            return IntentResult(Intent.MATH, "calculator", q, 0.9, "text reduces to an arithmetic expression")

    if _DATA.search(q) and len(_NUMBER.findall(q)) >= 2:
        return IntentResult(Intent.DATA_ANALYSIS, "data_analyzer", q, 0.8, "statistics wording with 2+ numbers")

    if _PROGRAMMING.search(q):
        return IntentResult(Intent.PROGRAMMING, None, q, 0.75, "programming topic; needs an LLM")

    if _RESEARCH.search(q):
        return IntentResult(Intent.WEB_RESEARCH, "web_search", q, 0.8, "asks for research/recent information")

    return IntentResult(Intent.GENERAL, None, q, 0.5, "no tool applies; needs an LLM")

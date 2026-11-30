"""Benchmark evaluator.

HONESTY NOTE: this is *not* an LLM judge. It runs each benchmark task through the
same intent router + tools the live agent uses and checks the output for an expected
substring. Tasks that need a language model (or a tool that is currently unavailable)
are SKIPPED and count as not-passed, so the score is a conservative coverage-weighted
pass rate. Nothing is randomised, and scores are never adjusted to look like progress.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from app.hyperagent.intent import classify_intent
from app.hyperagent.tool_runtime import run_tool

_DEFAULT_SUITE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "evaluation", "test_suite.json",
)


@dataclass
class EvaluationResult:
    total_score: float
    rubric_breakdown: Dict[str, float]
    test_results: List[Dict[str, Any]]
    total_tokens: int
    estimated_cost_usd: float
    judge_feedback: str


class LLMJudgeEvaluator:
    """Name kept for import compatibility; see module docstring."""

    def __init__(self, test_suite_path: Optional[str] = None):
        self.test_suite_path = test_suite_path or _DEFAULT_SUITE
        self.test_suite = self._load()

    def _load(self) -> List[Dict[str, Any]]:
        try:
            with open(self.test_suite_path, "r", encoding="utf-8") as f:
                suite = json.load(f)
            if isinstance(suite, list) and suite:
                return suite
        except (OSError, ValueError):
            pass
        return []

    def _run_task(self, task: Dict[str, Any]) -> Dict[str, Any]:
        label = f"{task.get('category', 'General')} ({task.get('id', 'task')})"
        weight = float(task.get("weight", 20))
        decision = classify_intent(task.get("prompt", ""))
        base = {"task": label, "weight": weight, "intent": decision.intent.value, "tool": decision.tool}
        if not decision.tool:
            return {**base, "status": "SKIPPED", "score": 0.0,
                    "reason": "needs a language model; the evaluator cannot grade it yet"}
        result = run_tool(decision.tool, decision.tool_input)
        if not result.ok:
            return {**base, "status": "SKIPPED", "score": 0.0,
                    "reason": f"tool {decision.tool} {result.status.value}: {result.error}"}
        expected: List[str] = [str(x).lower() for x in task.get("expect_contains", [])]
        if not expected:
            return {**base, "status": "SKIPPED", "score": 0.0, "reason": "no machine-checkable expectation"}
        passed = all(x in result.output.lower() for x in expected)
        return {**base, "status": "PASSED" if passed else "FAILED",
                "score": 100.0 if passed else 0.0, "output": result.output[:200]}

    def evaluate_generation(self, generation_id: str, prompt: str = "", code_mutations: str = "",
                            parent_score: float = 0.0) -> EvaluationResult:
        results = [self._run_task(t) for t in self.test_suite]
        total_w = sum(r["weight"] for r in results) or 1.0
        passed_w = sum(r["weight"] for r in results if r["status"] == "PASSED")
        counts = {s: sum(1 for r in results if r["status"] == s) for s in ("PASSED", "FAILED", "SKIPPED")}
        score = round(passed_w / total_w * 100.0, 1)
        feedback = (f"{generation_id}: {counts['PASSED']} passed, {counts['FAILED']} failed, "
                    f"{counts['SKIPPED']} skipped of {len(results)} tasks. Score = weight of passed tasks "
                    f"over total weight. The generation's prompt text is not used by this evaluator.")
        return EvaluationResult(
            total_score=score,
            rubric_breakdown={"tasks_passed": float(counts["PASSED"]), "tasks_failed": float(counts["FAILED"]),
                              "tasks_skipped": float(counts["SKIPPED"])},
            test_results=results, total_tokens=0, estimated_cost_usd=0.0, judge_feedback=feedback)


llm_judge_evaluator = LLMJudgeEvaluator()

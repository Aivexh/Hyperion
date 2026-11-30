"""Backend tests that need only the stdlib (+numpy). Run: cd backend && python -m unittest discover -s tests -v"""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from app.hyperagent.evaluator import LLMJudgeEvaluator
from app.hyperagent.executions import ExecutionStore
from app.hyperagent.intent import Intent, classify_intent
from app.hyperagent.search import SearchStatus, search_web
from app.hyperagent.task_agent import LLMError, TaskAgentExecutor
from app.hyperagent.timeutil import current_time_text, resolve_timezone
from app.hyperagent.tool_runtime import ToolStatus, describe_tools, run_tool

GEN = SimpleNamespace(generation_id="gen_t", prompt="sys", score=1.0)


class IntentTests(unittest.TestCase):
    def check(self, q, intent, tool):
        r = classify_intent(q)
        self.assertEqual((r.intent, r.tool), (intent, tool), q)

    def test_required_prompts(self):
        self.check("hii", Intent.GREETING, None)
        self.check("what is the time?", Intent.DATETIME, "current_time")
        self.check("calculate 25% of 200", Intent.MATH, "calculator")
        self.check("explain binary search", Intent.PROGRAMMING, None)
        self.check("write a Python program for Fibonacci numbers", Intent.PROGRAMMING, None)
        self.check("research the latest developments in AI agents", Intent.WEB_RESEARCH, "web_search")

    def test_unknown_never_defaults_to_search(self):
        self.check("capital of France", Intent.GENERAL, None)
        self.check("analyze my feelings", Intent.GENERAL, None)

    def test_time_complexity_is_not_a_time_query(self):
        self.assertNotEqual(classify_intent("what is the time complexity of binary search").intent, Intent.DATETIME)

    def test_timezone_phrase(self):
        self.assertEqual(classify_intent("what is the time in Tokyo?").tool_input, "Tokyo")
        self.assertEqual(classify_intent("what is the time?").tool_input, "Asia/Kolkata")


class TimeTests(unittest.TestCase):
    def test_default_is_kolkata_and_fixed_instant(self):
        now = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)
        self.assertIn("11:30:00 IST", current_time_text(None, now))

    def test_alias_and_invalid(self):
        self.assertEqual(resolve_timezone("tokyo").key, "Asia/Tokyo")
        with self.assertRaises(ValueError):
            resolve_timezone("Mars")


class ToolTests(unittest.TestCase):
    def test_calculator(self):
        r = run_tool("calculator", "calculate 25% of 200")
        self.assertTrue(r.ok); self.assertIn("= 50", r.output)
        self.assertIn("= 502", run_tool("calculator", "Calculate the result of (45 * 12) + sqrt(144) - 25% of 200.").output)

    def test_calculator_rejects_code(self):
        r = run_tool("calculator", "__import__('os').system('id')")
        self.assertEqual(r.status, ToolStatus.ERROR)

    def test_python_is_unavailable_not_success(self):
        self.assertEqual(run_tool("python_interpreter", "print(1)").status, ToolStatus.UNAVAILABLE)

    def test_unknown_tool_is_error_not_substituted(self):
        r = run_tool("nope", "x"); self.assertEqual(r.status, ToolStatus.ERROR)

    def test_registry_marks_python_unavailable(self):
        t = {x["name"]: x for x in describe_tools()}
        self.assertFalse(t["python_interpreter"]["available"]); self.assertTrue(t["calculator"]["available"])


def fake(*responses):
    it = iter(responses)
    return lambda url, params, timeout: next(it)


class SearchTests(unittest.TestCase):
    def run_search(self, *responses, **kw):
        return search_web("q", fetch=fake(*responses), sleep=lambda s: None, **kw)

    def test_202_then_results_retries(self):
        body = json.dumps({"AbstractText": "Turing was...", "AbstractURL": "http://x"})
        self.assertTrue(self.run_search((202, ""), (200, body)).ok)

    def test_202_forever_is_unavailable_not_ok(self):
        r = self.run_search((202, ""), (202, ""), (202, ""))
        self.assertEqual(r.status, SearchStatus.UNAVAILABLE); self.assertIn("202", r.error)

    def test_error_classes(self):
        self.assertEqual(self.run_search((429, "")).status, SearchStatus.RATE_LIMITED)
        self.assertEqual(self.run_search((401, "")).status, SearchStatus.AUTH_ERROR)
        self.assertEqual(self.run_search((503, "")).status, SearchStatus.UNAVAILABLE)
        self.assertEqual(self.run_search((200, "not json")).status, SearchStatus.BAD_RESPONSE)
        self.assertEqual(self.run_search((200, "[1]")).status, SearchStatus.BAD_RESPONSE)
        self.assertEqual(self.run_search((200, json.dumps({"AbstractText": ""}))).status, SearchStatus.EMPTY)

    def test_timeout_and_network(self):
        class ReadTimeout(Exception): pass
        def boom(*a): raise ReadTimeout()
        self.assertEqual(search_web("q", fetch=boom).status, SearchStatus.TIMEOUT)
        def down(*a): raise ConnectionError()
        self.assertEqual(search_web("q", fetch=down).status, SearchStatus.UNAVAILABLE)


async def collect(agent, q):
    return [e async for e in agent.execute_stream(q)]


def text(events):
    return "".join(e["content"] for e in events if e["type"] == "token")


class AgentTests(unittest.IsolatedAsyncioTestCase):
    def agent(self, **kw):
        kw.setdefault("llm_ready", False)
        return TaskAgentExecutor(generation=GEN, store=ExecutionStore(None), **kw)

    async def test_greeting_no_tool(self):
        ev = await collect(self.agent(), "hii")
        self.assertFalse(any(e["type"] == "tool_start" for e in ev))
        self.assertEqual(ev[-1]["status"], "COMPLETED"); self.assertIn("Hello", text(ev))

    async def test_math(self):
        ev = await collect(self.agent(), "calculate 25% of 200")
        self.assertEqual(ev[-1]["status"], "COMPLETED"); self.assertIn("= 50", text(ev))

    async def test_time(self):
        ev = await collect(self.agent(), "what is the time?")
        self.assertEqual(ev[-1]["status"], "COMPLETED"); self.assertIn("[Asia/Kolkata]", text(ev))

    async def test_python_failure_is_reported_as_failed(self):
        ev = await collect(self.agent(), "run this code: print(1)")
        self.assertEqual(ev[-1]["status"], "FAILED"); self.assertIn("couldn't complete", text(ev))

    async def test_search_failure_is_failed_not_completed(self):
        import app.hyperagent.tool_runtime as tr
        from app.hyperagent.search import SearchResult
        orig = tr.search_web
        tr.search_web = lambda q: SearchResult(SearchStatus.UNAVAILABLE, error="HTTP 202 never resolved")
        try:
            ev = await collect(self.agent(), "research the latest developments in AI agents")
        finally:
            tr.search_web = orig
        self.assertEqual(ev[-1]["status"], "FAILED"); self.assertIn("202", ev[-1]["error"])

    async def test_llm_needed_but_absent_fails_honestly(self):
        ev = await collect(self.agent(), "explain binary search")
        self.assertEqual(ev[-1]["status"], "FAILED"); self.assertIn("language model", ev[-1]["error"])

    async def test_llm_streaming_and_partial_and_failure(self):
        async def ok(system, user):
            yield "Binary "; yield "search"
        ev = await collect(self.agent(llm_ready=True, llm_stream=ok), "explain binary search")
        self.assertEqual((ev[-1]["status"], text(ev)), ("COMPLETED", "Binary search"))

        async def partial(system, user):
            yield "Binary "; raise LLMError("dropped")
        self.assertEqual((await collect(self.agent(llm_ready=True, llm_stream=partial), "explain binary search"))[-1]["status"], "PARTIAL")

        async def dead(system, user):
            raise LLMError("HTTP 401"); yield ""
        self.assertEqual((await collect(self.agent(llm_ready=True, llm_stream=dead), "explain binary search"))[-1]["status"], "FAILED")

    async def test_execution_is_recorded(self):
        store = ExecutionStore(None)
        a = TaskAgentExecutor(generation=GEN, store=store, llm_ready=False)
        ev = await collect(a, "calculate 25% of 200")
        rec = store.get(ev[-1]["task_id"])
        self.assertEqual((rec["status"], rec["tool"], rec["intent"]), ("COMPLETED", "calculator", "math"))
        self.assertEqual([s["kind"] for s in rec["steps"]], ["intent", "tool_start", "observation"])


class StoreAndEvalTests(unittest.TestCase):
    def test_store_persists_and_bounds(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "e.json"); s = ExecutionStore(p, max_records=2)
            for i in range(3):
                r = s.start(f"q{i}", "g"); s.finish(r, "COMPLETED", 5)
            self.assertEqual(len(s.list()), 2)
            self.assertEqual(len(ExecutionStore(p).list()), 2)
            self.assertEqual(s.stats()["COMPLETED"], 2)

    def test_evaluator_is_honest_and_never_forced_upward(self):
        e = LLMJudgeEvaluator()
        a = e.evaluate_generation("g", "short", parent_score=99.0)
        self.assertLess(a.total_score, 99.0)                      # old code forced parent+3.2
        b = e.evaluate_generation("g", "step-by-step verify markdown " * 50)
        self.assertEqual(a.total_score, b.total_score)            # prompt text is not scored
        self.assertTrue(all(t["status"] in ("PASSED", "FAILED", "SKIPPED") for t in a.test_results))


if __name__ == "__main__":
    unittest.main()


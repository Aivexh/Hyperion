"""TaskAgent: classify intent -> (optionally) run ONE tool -> report an honest status.

Event stream (SSE ``data:`` JSON), in order:
  status        generation loaded
  intent        the real classifier output (no model reasoning is exposed)
  tool_start    tool name + input            (tool intents only)
  observation   tool status/output/error     (tool intents only)
  token         answer text chunks
  done          final status: COMPLETED | FAILED | PARTIAL, task_id, duration_ms, error

Rules: a failed tool => FAILED (never "success"); no silent tool substitution;
no fabricated token/cost numbers.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any, AsyncIterator, Callable, Dict, Optional

from app.config import settings
from app.hyperagent.executions import ExecutionStore, execution_store
from app.hyperagent.intent import Intent, classify_intent
from app.hyperagent.tool_runtime import run_tool

LLMStream = Callable[[str, str], AsyncIterator[str]]


class LLMError(Exception):
    pass


GREETING_REPLY = (
    "Hello! I'm Hyperion. I can do arithmetic, tell you the current time in any timezone, "
    "run basic statistics on numbers, and look up encyclopedic topics. Ask me something."
)
SMALLTALK_REPLY = "Happy to help. What would you like to do?"
NO_LLM_MESSAGE = (
    "This request needs a language model, and none is active on this deployment. "
    "Set OPENAI_API_KEY and MOCK_MODE=false on the backend to enable it."
)


async def openai_stream(system: str, user: str) -> AsyncIterator[str]:
    """Stream text deltas from OpenAI. Raises LLMError on any non-200 or bad payload."""
    import httpx  # lazy

    payload = {
        "model": settings.OPENAI_MODEL,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.3,
        "stream": True,
    }
    headers = {"Authorization": f"Bearer {settings.OPENAI_API_KEY}", "Content-Type": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            async with client.stream("POST", "https://api.openai.com/v1/chat/completions",
                                     headers=headers, json=payload) as resp:
                if resp.status_code != 200:
                    raise LLMError(f"LLM provider returned HTTP {resp.status_code}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    try:
                        delta = json.loads(line[6:])["choices"][0]["delta"].get("content")
                    except (ValueError, KeyError, IndexError, TypeError):
                        raise LLMError("LLM provider returned an unreadable stream chunk") from None
                    if delta:
                        yield delta
    except httpx.HTTPError as exc:
        raise LLMError(f"LLM request failed ({type(exc).__name__})") from None


class TaskAgentExecutor:
    def __init__(self, generation_id: Optional[str] = None, *, generation: Any = None,
                 llm_stream: Optional[LLMStream] = None, store: Optional[ExecutionStore] = None,
                 llm_ready: Optional[bool] = None):
        if generation is None:
            from app.hyperagent.archive import archive_manager  # lazy: needs pydantic
            generation = (archive_manager.get_generation(generation_id) if generation_id else None) \
                or archive_manager.get_latest_generation()
        self.gen = generation
        self.store = store or execution_store
        self._llm_stream = llm_stream or openai_stream
        self._llm_ready = settings.llm_ready if llm_ready is None else llm_ready

    async def execute_stream(self, query: str) -> AsyncIterator[Dict[str, Any]]:
        t0 = time.perf_counter()
        gid = self.gen.generation_id
        rec = self.store.start(query, gid)
        task_id = rec["task_id"]

        def elapsed() -> int:
            return int((time.perf_counter() - t0) * 1000)

        yield {"type": "status", "task_id": task_id, "generation_id": gid,
               "message": f"Loaded generation {gid}"}

        decision = classify_intent(query)
        rec["intent"], rec["tool"] = decision.intent.value, decision.tool
        self.store.add_step(rec, "intent", **decision.to_dict())
        yield {"type": "intent", **decision.to_dict()}

        status, error, answer, streamed = "COMPLETED", None, "", False

        if decision.tool:
            self.store.add_step(rec, "tool_start", tool=decision.tool, input=decision.tool_input)
            yield {"type": "tool_start", "tool": decision.tool, "tool_input": decision.tool_input}
            result = await asyncio.to_thread(run_tool, decision.tool, decision.tool_input)
            self.store.add_step(rec, "observation", **result.to_dict())
            yield {"type": "observation", **result.to_dict(), "observation": result.output or result.error}
            if result.ok:
                answer = result.output
            else:
                status, error = "FAILED", result.error or "Tool failed."
                answer = f"I couldn't complete this: {error}"
        elif decision.intent == Intent.GREETING:
            answer = GREETING_REPLY
        elif decision.intent == Intent.SMALLTALK:
            answer = SMALLTALK_REPLY
        elif not self._llm_ready:
            status, error, answer = "FAILED", NO_LLM_MESSAGE, NO_LLM_MESSAGE
        else:
            got_any = False
            try:
                async for chunk in self._llm_stream(self.gen.prompt, query):
                    got_any = True
                    answer += chunk
                    yield {"type": "token", "content": chunk}
            except LLMError as exc:
                error = str(exc)
                status = "PARTIAL" if got_any else "FAILED"
            else:
                if not got_any:
                    status, error = "FAILED", "The language model returned an empty response."
            streamed = got_any
            if not got_any:
                answer = f"I couldn't complete this: {error}"

        if not streamed:
            for i in range(0, len(answer), 24):
                yield {"type": "token", "content": answer[i:i + 24]}
        self.store.finish(rec, status, elapsed(), error)
        yield {"type": "done", "task_id": task_id, "status": status, "error": error,
               "generation_id": gid, "intent": decision.intent.value, "tool": decision.tool,
               "duration_ms": elapsed()}

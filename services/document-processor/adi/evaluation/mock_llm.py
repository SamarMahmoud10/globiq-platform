"""A scripted stand-in for the model. It implements the same `generate` contract as the Gemini adapter and records every request it receives."""
import json

from ..llm import LLMResponse, ToolCall, Usage


class ScriptedLLM:
    """`script` maps a request task to a list of answers consumed in order; the last one repeats.
    An answer is a dict (the parsed JSON), a list of (tool name, args) for the tool step, an Exception (raised) or a callable(request) returning one of these."""
    name = "scripted"

    def __init__(self, script):
        self.script, self.requests = {k: list(v) for k, v in script.items()}, []

    def generate(self, request):
        self.requests.append(request)
        queue = self.script[request.task]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(item):
            item = item(request)
        if isinstance(item, Exception):
            raise item
        usage = Usage(10, 5, 15)
        if isinstance(item, list):
            return LLMResponse("", "scripted-model", self.name, usage, None, tuple(ToolCall(n, a) for n, a in item))
        return LLMResponse(json.dumps(item), "scripted-model", self.name, usage, item, ())

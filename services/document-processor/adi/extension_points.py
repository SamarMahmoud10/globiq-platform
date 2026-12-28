"""Extension points for the phases after ADI-03. INTERFACES ONLY: nothing here is implemented, registered or called.

ADI-03  Gemini integration, reflection and controlled tool use: IMPLEMENTED in `adi.reflection` (the bounded workflow, the typed verification tools, the claim validator, the structural
        gate) and `adi.llm`; the former `ReflectionStep` placeholder was replaced by `adi.reflection.workflow.run_reflection`.
ADI-04  understanding, planning, routing and dynamic tool use -> `LocalTool` below: a model REQUESTS a named tool; local code runs it. ADI-03's fixed registry (`adi.reflection.tools`)
        is deliberately NOT a planner: the model cannot choose documents, comparisons or routes.
ADI-05  cooperative agents, SentinelX and workflow reliability -> `adi.security_contract.SecurityGate` in front of every model call, tool request and model output. ADI-03 already
        calls that contract at each boundary (see `adi.reflection.gate`); a real SentinelX service only has to implement it.

Rules the later phases must keep (they are the reason these are Protocols and not frameworks):
  * deterministic verification (`adi.reports.*.verify_*`) stays independent of any model step and runs again AFTER any model-assisted rewrite;
  * model text may only contain placeholders; values are filled by local code from verified results;
  * every outbound model payload passes `adi.privacy.validate_outbound(..., CHANNEL_LLM)`, the closed vocabulary and the vault;
  * no orchestration framework (LangGraph, CrewAI, AutoGen) without explicit approval.
"""
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_fields: tuple = ()          # names of allowlisted inputs; opaque references only, never raw cell text or file content
    read_only: bool = True


class LocalTool(Protocol):
    """ADI-04: a tool the model may request. `run` executes locally and returns structured, privacy-checked data."""
    spec: ToolSpec

    def run(self, arguments: dict) -> dict: ...

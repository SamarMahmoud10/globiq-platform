"""Extension points for later phases. INTERFACES ONLY: nothing here is implemented, registered or called by ADI-01/02.

ADI-03  Gemini integration and reflection   -> `ReflectionStep`, fed by `adi.llm.LLMAdapter`; bounded loop count; every number is re-derived locally.
ADI-04  understanding, planning, routing and tool use -> `LocalTool`: the model REQUESTS a named tool; local code runs it. A model never computes an authoritative
        financial value and never opens a raw PDF / workbook.
ADI-05  cooperative agents, SentinelX and workflow reliability -> `adi.security_contract.SecurityGate` in front of every model call, tool request and model output.

Rules the later phases must keep (they are the reason these are Protocols and not frameworks):
  * deterministic verification (`adi.reports.*.verify_*`) stays independent of any model step and runs again AFTER any model-assisted rewrite;
  * model text may only contain placeholders; values are filled by `adi.privacy.assemble` from verified results;
  * every outbound model payload passes `adi.privacy.validate_outbound(..., CHANNEL_LLM)`;
  * no orchestration framework (LangGraph, CrewAI, AutoGen) without explicit approval.
"""
from dataclasses import dataclass, field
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


@dataclass(frozen=True)
class ReflectionFinding:
    code: str                         # e.g. 'NUMBER_NOT_IN_VERIFIED_FACTS'
    detail: str = ""
    blocking: bool = True


class ReflectionStep(Protocol):
    """ADI-03: reviews a draft report against the verified facts. Never edits numbers; returns findings, and a human reviews when it cannot resolve them."""
    max_rounds: int

    def review(self, draft_text: str, verified_facts: dict) -> list: ...

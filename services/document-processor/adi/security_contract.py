"""SentinelX integration contract (a CONTRACT only: nothing here detects anything).

What was found when this was written (repository inspection, ADI-01):
  * `apps/web/src/pages/dashboard/sentinel/` is a web dashboard with HARDCODED demo data (alerts, "document integrity" rows, policies). It calls no service.
  * No Python / API / model implementation of SentinelX exists in this repository or its worktrees.
  * `docs/04-ai-architecture` records "Full Chatbot / SentinelX" as not an independent deliverable for the first pilot, and says a monitor such as SentinelX
    observes and alerts but does not replace authorisation checks.
So SentinelX currently offers NO executable capability that an LLM-enabled workflow could call. Prompt-injection detection is therefore NOT implemented here (it would
duplicate SentinelX), and `UnavailableGate` is the only gate: it answers "unavailable", which every LLM path treats as "do not send".

When SentinelX gains a service, it implements `SecurityGate`; no other code changes. The contract below is the minimum an LLM-enabled workflow needs from it.
"""
from dataclasses import dataclass, field
from typing import Protocol

DIRECTION_TO_LLM = "to_llm"            # text about to be sent to a model
DIRECTION_FROM_LLM = "from_llm"        # model output about to be used
DIRECTION_TOOL_CALL = "tool_call"      # a tool request made by a model

ALLOW, BLOCK, REVIEW, UNAVAILABLE = "allow", "block", "human_review", "unavailable"

SENTINELX_STATUS = {
    "executable_component_found": False,
    "evidence": "web dashboard with hardcoded demo data only; no service, API, model or tests",
    "supported_capabilities": [],
    "claimed_but_unsupported": ["prompt-injection detection", "document integrity scanning", "security alerting", "policy enforcement"],
}


@dataclass(frozen=True)
class GateRequest:
    direction: str
    channel: str
    content: str = field(repr=False)          # local gate only; never logged
    content_sha256: str = ""
    context: str = ""                         # e.g. the workflow name


@dataclass(frozen=True)
class SecurityVerdict:
    decision: str                             # ALLOW | BLOCK | REVIEW | UNAVAILABLE
    inspected_by: str
    reasons: tuple = ()


class SecurityGate(Protocol):
    def inspect(self, request: GateRequest) -> SecurityVerdict: ...


class UnavailableGate:
    """The honest default: no security component is available, so nothing is cleared."""
    name = "unavailable"

    def inspect(self, request):
        return SecurityVerdict(UNAVAILABLE, self.name, ("no SentinelX service is available in this repository",))


class SecurityBlocked(Exception):
    def __init__(self, verdict):
        self.verdict = verdict
        super().__init__("security gate did not allow the request: %s" % verdict.decision)


def require_allow(gate, request):
    verdict = gate.inspect(request)
    if verdict.decision != ALLOW:
        raise SecurityBlocked(verdict)
    return verdict

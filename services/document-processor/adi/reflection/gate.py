"""Security gates for the model boundary.

SentinelX is Globiq's independent agentic-AI security component. No executable SentinelX exists in this repository (see adi/security_contract.py), so its slot holds the honest
`UnavailableGate`. Nothing here detects prompt injection and nothing here replaces SentinelX: when it gains a service implementing `SecurityGate`, it is placed in the slot and every
model call, model answer and tool request is inspected by it in addition to the checks below.

`StructuralPolicyGate` is a deterministic PROVENANCE check, not a detector. It allows a request to the model only if that exact text was built by this package's prompt renderer from
a closed-vocabulary payload that already passed the outbound policy and the vault (the renderer records the request's digest); it allows a model answer only if it is a bounded JSON
object free of credential, link, path and contact shapes; it allows a tool request only for a tool name it was told about. Document text is untrusted data: none of it ever reaches the
model, so there is no instruction in it to follow. Model output is untrusted too: it only ever selects among controlled claims, which local code validates.

`CompositeGate` requires every REQUIRED gate to allow. An optional gate that answers UNAVAILABLE (SentinelX today) is recorded, never counted as a pass.
"""
import json

from ..privacy import CHANNEL_NOTIFICATION, violations
from ..security_contract import ALLOW, BLOCK, DIRECTION_FROM_LLM, DIRECTION_TO_LLM, DIRECTION_TOOL_CALL, REVIEW, UNAVAILABLE, SecurityVerdict, UnavailableGate

MAX_ANSWER_CHARS = 20000


class StructuralPolicyGate:
    name = "adi-structural-policy"

    def __init__(self, known_tools=()):
        self._attested, self._tools = set(), set(known_tools)

    def attest(self, digest):
        """Record that a request with this digest was built by the renderer from a validated closed-vocabulary payload."""
        self._attested.add(digest)

    def inspect(self, request):
        d = request.direction
        if d == DIRECTION_TO_LLM:
            if request.content_sha256 in self._attested:
                return SecurityVerdict(ALLOW, self.name, ("built from a validated closed-vocabulary payload",))
            return SecurityVerdict(BLOCK, self.name, ("the request was not built by the prompt renderer",))
        if d == DIRECTION_FROM_LLM:
            text = request.content or ""
            if len(text) > MAX_ANSWER_CHARS:
                return SecurityVerdict(BLOCK, self.name, ("answer too long",))
            try:
                ok = isinstance(json.loads(text), dict)
            except ValueError:
                ok = False
            if not ok:
                return SecurityVerdict(BLOCK, self.name, ("the answer is not a JSON object",))
            found = [c for c in violations(text, CHANNEL_NOTIFICATION) if c not in ("UNRESOLVED_PLACEHOLDER", "TOO_LONG")]
            return SecurityVerdict(BLOCK if found else ALLOW, self.name, tuple(found))
        if d == DIRECTION_TOOL_CALL:
            name = (request.content or "").split("[", 1)[0].split("(", 1)[0]
            return SecurityVerdict(ALLOW if name in self._tools else BLOCK, self.name, () if name in self._tools else ("unknown tool",))
        return SecurityVerdict(BLOCK, self.name, ("unknown direction",))


class CompositeGate:
    """gates = [(gate, required)]. The verdict is BLOCK if any gate blocks, REVIEW if any asks for review, UNAVAILABLE if a REQUIRED gate is unavailable, otherwise ALLOW."""
    name = "composite"

    def __init__(self, gates):
        self.gates, self.trace = list(gates), []

    def inspect(self, request):
        verdicts = [(g, req, g.inspect(request)) for g, req in self.gates]
        self.trace = [(getattr(g, "name", type(g).__name__), req, v.decision) for g, req, v in verdicts]
        reasons = tuple(r for _, _, v in verdicts for r in v.reasons)
        for wanted in (BLOCK, REVIEW):
            if any(v.decision == wanted for _, _, v in verdicts):
                return SecurityVerdict(wanted, self.name, reasons)
        if any(req and v.decision != ALLOW for _, req, v in verdicts):
            return SecurityVerdict(UNAVAILABLE, self.name, reasons)
        return SecurityVerdict(ALLOW, self.name, reasons)

    def status(self):
        """-> {gate name: 'allow' | 'unavailable' | ...} from the last inspection, for the run record."""
        return {n: d for n, _, d in self.trace}


def build_gate(tool_names=(), sentinelx=None):
    """-> (CompositeGate, StructuralPolicyGate). SentinelX is an OPTIONAL slot today (`sentinelx` is None, so the unavailable gate sits there); the structural gate is required."""
    structural = StructuralPolicyGate(tool_names)
    return CompositeGate([(sentinelx or UnavailableGate(), False), (structural, True)]), structural

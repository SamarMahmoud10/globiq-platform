"""ADI-01 / ADI-02: LLM adapter foundation, privacy boundary, notification layer and deterministic report delivery.

Scope of this package (see docs/05-contracts/adi/README.md):
  * ADI-01  foundation: config, provider-independent LLM adapter (disabled by default, never called here), privacy boundary, SentinelX integration contract, notification interface.
  * ADI-02  existing Excel / PDF agent results -> deterministic verification -> report formatter -> notification policy -> approved delivery.

No LLM takes part in any ADI-01/02 flow. Nothing here changes the Excel engine, the NLP stages or the local agent; this package only READS their structured results.
"""

ADI_VERSION = "adi/0.1"

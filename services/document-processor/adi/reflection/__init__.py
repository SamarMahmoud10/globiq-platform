"""ADI-03: bounded, evidence-grounded reflection over an existing, deterministically verified Excel or PDF report.

Pipeline:  verified result -> privacy-approved context -> draft (structured claims) -> critique -> optional local verification tools -> revised draft
           -> final deterministic validation -> local assembly of the text from the report's own segments.

A model never sees a document, a value or an identifier; it sees opaque references and closed vocabularies. A model never writes a number: it orders and selects
statement blocks and findings that local code renders from verified results. When any step fails, the original deterministic report is kept and labelled as unreviewed.
"""

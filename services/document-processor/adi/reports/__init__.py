"""Report formatters: structured agent result -> deterministic verification -> concise WhatsApp text. One formatter per agent; neither calls an LLM or the network."""
from .common import ReportBundle, ReportError, ReportOptions, ReportRefused, Verification
from .excel import excel_report, verify_excel_result
from .pdf import pdf_report, verify_pdf_report

__all__ = ["ReportBundle", "ReportError", "ReportOptions", "ReportRefused", "Verification", "excel_report", "verify_excel_result", "pdf_report", "verify_pdf_report"]

"""Report formatters: structured agent result -> deterministic verification -> concise WhatsApp text. One formatter per agent; neither calls an LLM or the network."""
from .common import ReportBundle, ReportError, ReportOptions, ReportRefused, Verification
from .common import FindingLine, Layout, Segment
from .excel import ManualFigure, excel_layout, excel_report, verify_excel_result
from .pdf import pdf_layout, pdf_report, verify_pdf_report

__all__ = ["FindingLine", "ManualFigure", "Layout", "Segment", "excel_layout", "pdf_layout", "ReportBundle", "ReportError", "ReportOptions", "ReportRefused", "Verification", "excel_report", "verify_excel_result", "pdf_report", "verify_pdf_report"]

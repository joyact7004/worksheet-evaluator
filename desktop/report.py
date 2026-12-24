"""Expose the shared approved report renderer to the desktop app."""
from backend.report_html import render_report

__all__ = ["render_report"]

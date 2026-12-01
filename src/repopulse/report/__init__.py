"""Report rendering: the shared :class:`AnalysisReport` model and its output formats."""

from repopulse.report.models import (
    SCHEMA_VERSION,
    AnalysisReport,
    AnalysisWindow,
    ComparisonReport,
    DataCounts,
    RunMeta,
    build_report,
)
from repopulse.report.sparkline import sparkline
from repopulse.report.terminal import FetchProgress, render_comparison, render_report

__all__ = [
    "SCHEMA_VERSION",
    "AnalysisReport",
    "AnalysisWindow",
    "ComparisonReport",
    "DataCounts",
    "FetchProgress",
    "RunMeta",
    "build_report",
    "render_comparison",
    "render_report",
    "sparkline",
]

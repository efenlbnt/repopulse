"""Optional AI summary of an analysis report (Claude API).

Only the models are re-exported here: ``repopulse.report`` imports :class:`AISummary`, so
this package must not import the summarizer (which imports the report) at import time.
Use ``repopulse.ai.summarizer`` for :func:`~repopulse.ai.summarizer.summarize`.
"""

from repopulse.ai.models import AISummary, AISummaryContent

__all__ = ["AISummary", "AISummaryContent"]

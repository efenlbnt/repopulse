"""Data models of the AI summary (pure Pydantic; no imports from ``repopulse.report``)."""

from pydantic import BaseModel, ConfigDict


class AISummaryContent(BaseModel):
    """The part of the summary the model writes; its JSON schema is the output format."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    overview: str
    strengths: list[str]
    risks: list[str]
    recommendations: list[str]


class AISummary(AISummaryContent):
    """An AI-written health summary plus how it was produced."""

    model: str
    """The model that wrote the summary (the fallback model if the requested one declined)."""
    prompt_version: str

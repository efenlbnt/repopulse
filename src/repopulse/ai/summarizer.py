"""Write an AI health summary of an :class:`AnalysisReport` with the Claude API.

One structured-output request per report: the response must match the JSON schema of
:class:`AISummaryContent`. The SDK already retries 429 / 5xx responses and timeouts once;
every remaining failure becomes an :class:`AISummaryError` with a short message that is
safe to show to users (it never contains the API key or server-provided text).
"""

import re

import anthropic
from anthropic import AsyncAnthropic
from pydantic import ValidationError

from repopulse.ai.models import AISummary, AISummaryContent
from repopulse.ai.prompts import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt
from repopulse.config import Settings
from repopulse.report.models import AnalysisReport

_OUTPUT_SCHEMA = anthropic.transform_schema(AISummaryContent)
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
"""Lets the API retry on the model's default fallback model when the requested one declines.
Models without fallback support ignore ``fallbacks="default"`` and run alone."""
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
"""C0/C1 control characters except tab and newline (e.g. ESC, which drives terminals)."""


class AISummaryError(Exception):
    """The summary could not be produced; ``str(exc)`` is a short, user-facing reason."""


async def summarize(
    report: AnalysisReport,
    settings: Settings,
    *,
    client: AsyncAnthropic | None = None,
) -> AISummary:
    """Ask ``settings.ai_model`` for a summary of ``report``.

    ``client`` is used as given (and left open); without it a client is created from
    ``settings.anthropic_api_key`` / ``settings.ai_timeout_seconds`` and closed afterwards.
    Raises :class:`AISummaryError` on any failure, including a missing API key.
    """
    if client is not None:
        return await _summarize(report, settings, client)
    if settings.anthropic_api_key is None:
        msg = "ANTHROPIC_API_KEY is not set"
        raise AISummaryError(msg)
    async with AsyncAnthropic(
        api_key=settings.anthropic_api_key.get_secret_value(),
        timeout=settings.ai_timeout_seconds,
        max_retries=1,  # a CLI user should not wait through three long timeouts
    ) as owned:
        return await _summarize(report, settings, owned)


async def _summarize(
    report: AnalysisReport, settings: Settings, client: AsyncAnthropic
) -> AISummary:
    try:
        response = await client.beta.messages.create(
            model=settings.ai_model,
            max_tokens=settings.ai_max_tokens,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": build_user_prompt(report)}],
            output_config={
                "effort": "medium",
                "format": {"type": "json_schema", "schema": _OUTPUT_SCHEMA},
            },
            betas=[_FALLBACK_BETA],
            fallbacks="default",
        )
    except anthropic.AnthropicError as exc:
        raise AISummaryError(_error_message(exc, settings)) from None

    if response.stop_reason == "refusal":
        msg = "the model declined to summarize this repository"
        raise AISummaryError(msg)
    if response.stop_reason == "max_tokens":
        msg = f"the response hit the token limit (REPOPULSE_AI_MAX_TOKENS={settings.ai_max_tokens})"
        raise AISummaryError(msg)

    # After a fallback, only the text following the last fallback block is the answer.
    model, text = response.model, ""
    for block in response.content:
        if block.type == "fallback":
            model, text = block.to.model, ""
        elif block.type == "text":
            text += block.text
    try:
        content = AISummaryContent.model_validate_json(text)
    except ValidationError:
        msg = "the model returned an invalid summary"
        raise AISummaryError(msg) from None
    # Model text is shown in terminals: drop control characters such as ESC sequences.
    return AISummary(
        overview=_clean(content.overview),
        strengths=[_clean(item) for item in content.strengths],
        risks=[_clean(item) for item in content.risks],
        recommendations=[_clean(item) for item in content.recommendations],
        model=model,
        prompt_version=PROMPT_VERSION,
    )


def _clean(text: str) -> str:
    return _CONTROL_CHARS.sub("", text)


def _error_message(exc: anthropic.AnthropicError, settings: Settings) -> str:
    """A short reason for ``exc`` built from its type only (no server text, no secrets)."""
    if isinstance(exc, anthropic.AuthenticationError):
        return "the Anthropic API rejected ANTHROPIC_API_KEY (invalid or revoked)"
    if isinstance(exc, anthropic.PermissionDeniedError):
        return f"ANTHROPIC_API_KEY has no access to model {settings.ai_model!r}"
    if isinstance(exc, anthropic.NotFoundError):
        return f"model {settings.ai_model!r} was not found (check REPOPULSE_AI_MODEL)"
    if isinstance(exc, anthropic.RateLimitError):
        return "rate limited by the Anthropic API"
    if isinstance(exc, anthropic.BadRequestError):
        return f"HTTP 400 from the Anthropic API (check REPOPULSE_AI_MODEL={settings.ai_model})"
    if isinstance(exc, anthropic.APIStatusError):
        return f"the Anthropic API returned HTTP {exc.status_code}"
    if isinstance(exc, anthropic.APITimeoutError):
        return f"the Anthropic API did not answer within {settings.ai_timeout_seconds:g}s"
    if isinstance(exc, anthropic.APIConnectionError):
        return "could not connect to the Anthropic API"
    return "the Anthropic API request failed"

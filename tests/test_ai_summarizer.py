"""Tests for :func:`repopulse.ai.summarizer.summarize` without any network access.

The SDK's HTTP layer (``httpx2``) is not seen by respx, so a small fake client is injected
via ``client=``. Responses are real :class:`BetaMessage` objects and errors are the SDK's
own exception classes, built around real ``httpx2`` requests / responses.
"""

import json
from types import TracebackType
from typing import Any, Self, cast

import anthropic
import httpx2
import pytest
from anthropic import AsyncAnthropic
from anthropic.types.beta import BetaMessage
from pydantic import SecretStr

from repopulse.ai import summarizer
from repopulse.ai.models import AISummary, AISummaryContent
from repopulse.ai.prompts import PROMPT_VERSION, SYSTEM_PROMPT, build_user_prompt
from repopulse.ai.summarizer import AISummaryError, summarize
from repopulse.config import Settings
from repopulse.models import Repo, RepoSnapshot
from repopulse.report import AnalysisReport, build_report
from tests.metrics_factories import commit, dt

KEY = "sk-ant-test-SECRET-0123456789"
MODEL = "claude-sonnet-5-5"
FALLBACK_MODEL = "claude-haiku-5-5"
CONTENT: dict[str, Any] = {
    "overview": "Active project with fast reviews.",
    "strengths": ["Median PR merge time is 5.2h."],
    "risks": ["Bus factor is 1."],
    "recommendations": ["Onboard a second maintainer."],
}
REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.fixture(scope="module")
def report() -> AnalysisReport:
    repo = Repo(
        full_name="acme/rocket",
        description=None,
        default_branch="main",
        stargazers_count=1,
        forks_count=0,
        open_issues_count=0,
        created_at=dt(2020, 1, 1),
        pushed_at=dt(2026, 11, 30),
        archived=False,
        language=None,
        license_spdx_id=None,
    )
    snapshot = RepoSnapshot(
        repo=repo,
        since=dt(2026, 9, 2),
        fetched_at=dt(2026, 12, 1),
        commits=(commit("alice", dt(2026, 10, 1)),),
    )
    return build_report(
        snapshot, tool_version="0.0.0", generated_at=dt(2026, 12, 1), cache_enabled=True
    )


@pytest.fixture
def settings() -> Settings:
    return Settings(
        anthropic_api_key=SecretStr(KEY),
        ai_model=MODEL,
        ai_max_tokens=2048,
        ai_timeout_seconds=7.5,
    )


# --- fakes ---------------------------------------------------------------------------------


def _message(
    content: list[dict[str, Any]], *, stop_reason: str = "end_turn", model: str = MODEL
) -> BetaMessage:
    return BetaMessage.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1200, "output_tokens": 300},
        }
    )


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _fallback(to: str) -> dict[str, Any]:
    return {
        "type": "fallback",
        "from": {"model": MODEL},
        "to": {"model": to},
        "trigger": {"type": "refusal", "category": None},
    }


class _FakeMessages:
    def __init__(self, result: BetaMessage | BaseException) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> BetaMessage:
        self.calls.append(kwargs)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class _FakeBeta:
    def __init__(self, messages: _FakeMessages) -> None:
        self.messages = messages


class FakeClient:
    """Just enough of :class:`AsyncAnthropic` for ``client.beta.messages.create``."""

    def __init__(self, result: BetaMessage | BaseException) -> None:
        self.messages = _FakeMessages(result)
        self.beta = _FakeBeta(self.messages)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.messages.calls


async def _summarize(
    report: AnalysisReport, settings: Settings, result: BetaMessage | BaseException
) -> tuple[AISummary, FakeClient]:
    client = FakeClient(result)
    summary = await summarize(report, settings, client=cast(AsyncAnthropic, client))
    return summary, client


async def _summary_error(
    report: AnalysisReport, settings: Settings, result: BetaMessage | BaseException
) -> AISummaryError:
    with pytest.raises(AISummaryError) as exc_info:
        await _summarize(report, settings, result)
    return exc_info.value


def _status_error(cls: type[anthropic.APIStatusError], code: int) -> anthropic.APIStatusError:
    body = {"type": "error", "error": {"type": "x", "message": f"bad key {KEY}"}}
    response = httpx2.Response(code, request=REQUEST, json=body)
    return cls(f"Error code: {code} - {body} {KEY}", response=response, body=body)


# --- success -------------------------------------------------------------------------------


async def test_successful_response_becomes_a_summary(
    report: AnalysisReport, settings: Settings
) -> None:
    thinking = {"type": "thinking", "thinking": "", "signature": "sig"}
    message = _message([thinking, _text(json.dumps(CONTENT))])

    summary, _ = await _summarize(report, settings, message)

    assert summary == AISummary(**CONTENT, model=MODEL, prompt_version=PROMPT_VERSION)


async def test_request_parameters(report: AnalysisReport, settings: Settings) -> None:
    _, client = await _summarize(report, settings, _message([_text(json.dumps(CONTENT))]))

    [call] = client.calls
    assert call == {
        "model": MODEL,
        "max_tokens": 2048,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": build_user_prompt(report)}],
        "output_config": {
            "effort": "medium",
            "format": {
                "type": "json_schema",
                "schema": anthropic.transform_schema(AISummaryContent),
            },
        },
        "betas": ["server-side-fallback-2026-07-01"],
        "fallbacks": "default",
    }
    # Not supported together with adaptive thinking / effort on current models.
    assert not {"thinking", "temperature", "top_p", "top_k"} & call.keys()


async def test_terminal_control_characters_are_removed(
    report: AnalysisReport, settings: Settings
) -> None:
    content = {
        **CONTENT,
        "overview": "Fine\x1b]8;;https://evil.example\x07link\x1b]8;;\x07 and \x1b[31mred\nnext",
        "risks": ["bell\x07 and \x9bCSI"],
    }

    summary, _ = await _summarize(report, settings, _message([_text(json.dumps(content))]))

    assert summary.overview == "Fine]8;;https://evil.examplelink]8;; and [31mred\nnext"
    assert summary.risks == ["bell and CSI"]


def test_output_schema_matches_the_content_model() -> None:
    schema = anthropic.transform_schema(AISummaryContent)

    assert set(schema["required"]) == set(schema["properties"]) == set(CONTENT)
    assert schema["additionalProperties"] is False


async def test_text_split_over_several_blocks_is_joined(
    report: AnalysisReport, settings: Settings
) -> None:
    text = json.dumps(CONTENT)
    message = _message([_text(text[:20]), _text(text[20:])])

    summary, _ = await _summarize(report, settings, message)

    assert summary.overview == CONTENT["overview"]


async def test_fallback_uses_the_text_after_it_and_records_the_fallback_model(
    report: AnalysisReport, settings: Settings
) -> None:
    message = _message(
        [_text('{"overview": "cut o'), _fallback(FALLBACK_MODEL), _text(json.dumps(CONTENT))],
        model=MODEL,
    )

    summary, _ = await _summarize(report, settings, message)

    assert summary.model == FALLBACK_MODEL
    assert summary.overview == CONTENT["overview"]


# --- unusable responses --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stop_reason", "expected"),
    [
        ("refusal", "the model declined to summarize this repository"),
        ("max_tokens", "the response hit the token limit (REPOPULSE_AI_MAX_TOKENS=2048)"),
    ],
)
async def test_unfinished_response_is_an_error(
    report: AnalysisReport, settings: Settings, stop_reason: str, expected: str
) -> None:
    message = _message([_text('{"overview": "Act')], stop_reason=stop_reason)

    error = await _summary_error(report, settings, message)

    assert str(error) == expected


@pytest.mark.parametrize(
    "content",
    [
        [_text("Here is the summary: not JSON")],
        [_text(json.dumps({**CONTENT, "strengths": "not a list"}))],
        [_text(json.dumps({k: v for k, v in CONTENT.items() if k != "risks"}))],
        [_text(json.dumps({**CONTENT, "score": 3}))],
        [],
    ],
    ids=["not-json", "wrong-type", "missing-field", "extra-field", "no-text"],
)
async def test_invalid_summary_is_an_error(
    report: AnalysisReport, settings: Settings, content: list[dict[str, Any]]
) -> None:
    error = await _summary_error(report, settings, _message(content))

    assert str(error) == "the model returned an invalid summary"
    assert error.__cause__ is None
    assert error.__suppress_context__


# --- SDK errors ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (
            _status_error(anthropic.AuthenticationError, 401),
            "the Anthropic API rejected ANTHROPIC_API_KEY (invalid or revoked)",
        ),
        (
            _status_error(anthropic.PermissionDeniedError, 403),
            f"ANTHROPIC_API_KEY has no access to model '{MODEL}'",
        ),
        (
            _status_error(anthropic.NotFoundError, 404),
            f"model '{MODEL}' was not found (check REPOPULSE_AI_MODEL)",
        ),
        (_status_error(anthropic.RateLimitError, 429), "rate limited by the Anthropic API"),
        (
            _status_error(anthropic.BadRequestError, 400),
            f"HTTP 400 from the Anthropic API (check REPOPULSE_AI_MODEL={MODEL})",
        ),
        (
            _status_error(anthropic.InternalServerError, 500),
            "the Anthropic API returned HTTP 500",
        ),
        (_status_error(anthropic.OverloadedError, 529), "the Anthropic API returned HTTP 529"),
        (
            anthropic.APITimeoutError(request=REQUEST),
            "the Anthropic API did not answer within 7.5s",
        ),
        (
            anthropic.APIConnectionError(message=f"connect failed {KEY}", request=REQUEST),
            "could not connect to the Anthropic API",
        ),
        (anthropic.AnthropicError(f"unexpected {KEY}"), "the Anthropic API request failed"),
    ],
    ids=[
        "401",
        "403",
        "404",
        "429",
        "400",
        "500",
        "529",
        "timeout",
        "connection",
        "other",
    ],
)
async def test_sdk_errors_become_short_messages(
    report: AnalysisReport, settings: Settings, exc: anthropic.AnthropicError, expected: str
) -> None:
    error = await _summary_error(report, settings, exc)

    assert str(error) == expected
    # ``raise ... from None``: the SDK error (with server text) is not chained either.
    assert error.__cause__ is None
    assert error.__suppress_context__


@pytest.mark.parametrize("status", [401, 403, 404, 400, 429, 500])
async def test_error_messages_never_contain_the_api_key(
    report: AnalysisReport, settings: Settings, status: int
) -> None:
    exc = anthropic.APIStatusError(
        f"server said {KEY}",
        response=httpx2.Response(status, request=REQUEST, text=KEY),
        body={"message": KEY},
    )

    error = await _summary_error(report, settings, exc)

    assert KEY not in str(error)
    assert "SECRET" not in repr(error)


# --- client ownership ----------------------------------------------------------------------


async def test_missing_api_key_is_an_error_without_creating_a_client(
    report: AnalysisReport, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_client(**kwargs: Any) -> None:
        raise AssertionError("AsyncAnthropic must not be created without a key")

    monkeypatch.setattr(summarizer, "AsyncAnthropic", no_client)

    with pytest.raises(AISummaryError, match=r"^ANTHROPIC_API_KEY is not set$"):
        await summarize(report, Settings())


class _OwnedClient(FakeClient):
    """Stands in for ``AsyncAnthropic(...)``: records its arguments and whether it closed."""

    instances: list["_OwnedClient"] = []  # noqa: RUF012 - test bookkeeping
    result: BetaMessage | BaseException

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(self.result)
        self.kwargs = kwargs
        self.closed = False
        _OwnedClient.instances.append(self)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.closed = True


@pytest.mark.parametrize(
    "result",
    [_message([_text(json.dumps(CONTENT))]), _status_error(anthropic.RateLimitError, 429)],
    ids=["success", "error"],
)
async def test_without_client_one_is_created_from_settings_and_closed(
    report: AnalysisReport,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    result: BetaMessage | BaseException,
) -> None:
    _OwnedClient.instances = []
    _OwnedClient.result = result
    monkeypatch.setattr(summarizer, "AsyncAnthropic", _OwnedClient)

    try:
        await summarize(report, settings)
    except AISummaryError:
        assert isinstance(result, BaseException)

    [client] = _OwnedClient.instances
    assert client.kwargs == {"api_key": KEY, "timeout": 7.5, "max_retries": 1}
    assert len(client.calls) == 1
    assert client.closed

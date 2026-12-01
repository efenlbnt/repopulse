"""Tests for the single-file HTML report (:func:`repopulse.report.html.render_html`).

The page is checked structurally: it is parsed with the stdlib :mod:`html.parser` into a
small element tree and the assertions rely on the template's stable ids / classes, not on
the wording of the copy. The embedded chart data (``var charts = [...]``) is decoded and
compared with the report it was rendered from.

Snapshot: the vendored plotly.js bundle (~1.2 MB) is replaced by a fixed placeholder
before the HTML is snapshotted, so the snapshot stays small and readable. Regenerate after
an intended change with::

    uv run pytest tests/test_report_html.py --snapshot-update
"""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from html.parser import HTMLParser
from importlib.resources import files
from typing import Any

import pytest
from syrupy.assertion import SnapshotAssertion
from syrupy.extensions.single_file import SingleFileSnapshotExtension, WriteMode

from repopulse.ai.models import AISummary
from repopulse.formatting import DASH
from repopulse.models import Repo, RepoSnapshot
from repopulse.report import AnalysisReport, build_report
from repopulse.report.html import render_html
from tests.metrics_factories import (
    commit,
    contributor,
    dt,
    issue,
    issue_response,
    pr,
    pr_response,
    release,
)

SINCE = dt(2026, 9, 2)
UNTIL = dt(2026, 12, 1)
H = timedelta(hours=1)

EVIL_DESCRIPTION = "Rockets </script><script>alert(1)</script> & friends"
EVIL_AUTHOR = "<img src=x onerror=alert(1)>"
LONG_AUTHOR = "a-very-long-login-name-indeed"
"""Longer than the 20-character axis label limit."""

AI_SUMMARY = AISummary(
    overview="An active project with fast reviews, carried by a small core team.",
    strengths=["Pull requests are reviewed within an hour", "Two releases in the window"],
    risks=["Three authors make half of the commits", "Most sampled issues got no reply"],
    recommendations=["Grow the reviewer pool", "Triage new issues weekly"],
    model="claude-test-1",
    prompt_version="7",
)
CHART_IDS = ("chart-commits", "chart-authors", "chart-pr-merge", "chart-issue-age")
PLOTLY_PLACEHOLDER = "/* plotly-basic.min.js (vendored bundle, omitted from the snapshot) */"
VOID_ELEMENTS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source"}
    | {"track", "wbr"}
)
_CHARTS_JSON = re.compile(r"var charts = (.*);\n")


# --------------------------------------------------------------------------- reports


def _repo(*, description: str | None = EVIL_DESCRIPTION, archived: bool = False) -> Repo:
    return Repo(
        full_name="acme/rocket",
        description=description,
        default_branch="main",
        stargazers_count=12345,
        forks_count=678,
        open_issues_count=4,
        created_at=dt(2020, 1, 1),
        pushed_at=UNTIL,
        archived=archived,
        language="Python",
        license_spdx_id="MIT",
    )


def _full_report() -> AnalysisReport:
    """Every chart has data; 13 human authors, so the contributor chart has "Others"."""
    authors = [
        *["alice"] * 8,
        *["bob"] * 5,
        *[EVIL_AUTHOR] * 4,
        *[LONG_AUTHOR] * 3,
        *(f"dev{i}" for i in range(9)),
    ]
    commits = (
        *(commit(a, SINCE + timedelta(days=1 + 3 * i, hours=5)) for i, a in enumerate(authors)),
        commit("dependabot[bot]", SINCE + timedelta(days=5), bot=True),
    )
    prs = (
        pr(1, dt(2026, 10, 1), merged=dt(2026, 10, 1) + 0.5 * H),
        pr(2, dt(2026, 10, 5), merged=dt(2026, 10, 5) + 5.6 * H),
        pr(3, dt(2026, 10, 9), merged=dt(2026, 10, 9) + 77 * H),
        pr(4, dt(2026, 10, 12), merged=dt(2026, 10, 12) + 80 * H),
        pr(5, dt(2026, 11, 20)),
    )
    issues = (
        issue(10, dt(2026, 10, 2), closed=dt(2026, 10, 4)),
        issue(11, dt(2026, 10, 12), closed=dt(2026, 10, 20)),
        issue(12, dt(2026, 11, 30, 12)),
        issue(13, dt(2026, 11, 25)),
        issue(14, dt(2026, 9, 10)),
    )
    snapshot = RepoSnapshot(
        repo=_repo(),
        since=SINCE,
        fetched_at=UNTIL,
        commits=commits,
        pull_requests=prs,
        issues=issues,
        contributors=(contributor("alice", 500), contributor("bob", 40)),
        releases=(release("v1.0.0", dt(2026, 9, 20)), release("v1.1.0", dt(2026, 11, 1))),
        pr_responses=(
            pr_response(1, dt(2026, 10, 1) + 0.25 * H),
            pr_response(2, dt(2026, 10, 5) + 0.75 * H),
            pr_response(5, None),
        ),
        issue_responses=(
            issue_response(10, dt(2026, 10, 2) + 3 * H),
            issue_response(11, None),
            issue_response(12, None),
        ),
        response_sample_size=30,
    )
    return build_report(
        snapshot,
        tool_version="0.0.0",
        generated_at=UNTIL,
        cache_enabled=True,
        elapsed_seconds=1.5,
        rate_limit_remaining=4870,
        rate_limit_limit=5000,
    )


def _empty_report() -> AnalysisReport:
    """No commits, pull requests, issues or releases; everything came from the cache."""
    snapshot = RepoSnapshot(
        repo=_repo(description=None, archived=True), since=SINCE, fetched_at=UNTIL
    )
    return build_report(
        snapshot,
        tool_version="0.0.0",
        generated_at=UNTIL,
        cache_enabled=True,
        sampling_disabled_reason="no GITHUB_TOKEN",
    )


def _ai_report(summary: AISummary = AI_SUMMARY) -> AnalysisReport:
    """The full report with an AI summary."""
    return _full_report().model_copy(update={"ai_summary": summary})


def _authors_report(commits_per_author: dict[str, int]) -> AnalysisReport:
    """Only commits, ``n`` of them per author (for the contributor chart)."""
    commits = tuple(
        commit(author, SINCE + timedelta(days=1, hours=i))
        for author, n in commits_per_author.items()
        for i in range(n)
    )
    snapshot = RepoSnapshot(repo=_repo(), since=SINCE, fetched_at=UNTIL, commits=commits)
    return build_report(snapshot, tool_version="0.0.0", generated_at=UNTIL, cache_enabled=True)


@pytest.fixture(scope="module")
def report() -> AnalysisReport:
    return _full_report()


@pytest.fixture(scope="module")
def page(report: AnalysisReport) -> str:
    return render_html(report)


@pytest.fixture(scope="module")
def plotly_js() -> str:
    resource = files("repopulse.report").joinpath("vendor/plotly-basic.min.js")
    return resource.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- HTML parsing


@dataclass
class Element:
    tag: str
    attrs: dict[str, str | None]
    children: list["Element | str"] = field(default_factory=list)

    @property
    def classes(self) -> list[str]:
        return (self.attrs.get("class") or "").split()

    @property
    def text(self) -> str:
        return "".join(c if isinstance(c, str) else c.text for c in self.children)

    def iter(self) -> Iterator["Element"]:
        for child in self.children:
            if isinstance(child, Element):
                yield child
                yield from child.iter()

    def find_all(self, tag: str | None = None, *, cls: str | None = None) -> list["Element"]:
        return [
            e
            for e in self.iter()
            if (tag is None or e.tag == tag) and (cls is None or cls in e.classes)
        ]

    def find(self, tag: str | None = None, *, cls: str | None = None) -> "Element":
        matches = self.find_all(tag, cls=cls)
        assert len(matches) == 1, f"expected one <{tag} class={cls}>, found {len(matches)}"
        return matches[0]

    def by_id(self, element_id: str) -> "Element":
        matches = [e for e in self.iter() if e.attrs.get("id") == element_id]
        assert len(matches) == 1, f"expected one #{element_id}, found {len(matches)}"
        return matches[0]


class _TreeBuilder(HTMLParser):
    """Builds an :class:`Element` tree and records structural errors instead of fixing them."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#document", {})
        self.stack = [self.root]
        self.declarations: list[str] = []
        self.errors: list[str] = []

    def handle_decl(self, decl: str) -> None:
        self.declarations.append(decl)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = Element(tag, dict(attrs))
        self.stack[-1].children.append(element)
        if tag not in VOID_ELEMENTS:
            self.stack.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in VOID_ELEMENTS:
            self.errors.append(f"self-closing non-void <{tag}/>")
        self.stack[-1].children.append(Element(tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        if self.stack[-1].tag != tag:
            self.errors.append(f"</{tag}> closes <{self.stack[-1].tag}>")
            return
        self.stack.pop()

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)

    def close(self) -> None:
        super().close()
        self.errors.extend(f"<{e.tag}> never closed" for e in self.stack[1:])


def _parse(html: str) -> _TreeBuilder:
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    return builder


def _charts_json(html: str) -> str:
    match = _CHARTS_JSON.search(html)
    assert match is not None, "embedded chart data not found"
    return match.group(1)


def _charts(html: str) -> dict[str, dict[str, Any]]:
    """The embedded chart list, keyed by chart id."""
    charts: list[dict[str, Any]] = json.loads(_charts_json(html))
    return {chart["id"]: chart for chart in charts}


def _metric_values(doc: Element) -> dict[str, str]:
    """``{metric name: value cell}`` of the metrics table."""
    rows = doc.by_id("metrics").find("table").find_all("tr")
    cells = [row.find_all("td") for row in rows]
    return {tds[0].text: tds[1].text for tds in cells if tds}


# --------------------------------------------------------------------------- validity


def test_html_is_well_formed(page: str) -> None:
    parsed = _parse(page)

    assert parsed.errors == []
    assert [d.lower() for d in parsed.declarations] == ["doctype html"]
    assert page.lower().startswith("<!doctype html>")
    root_elements = parsed.root.find_all()
    assert [e.tag for e in parsed.root.children if isinstance(e, Element)] == ["html"]
    for tag in ("html", "head", "body"):
        assert sum(e.tag == tag for e in root_elements) == 1
    head = parsed.root.find("head")
    assert any((m.attrs.get("charset") or "").lower() == "utf-8" for m in head.find_all("meta"))


def test_empty_report_html_is_well_formed() -> None:
    assert _parse(render_html(_empty_report())).errors == []


def test_ai_report_html_is_well_formed() -> None:
    assert _parse(render_html(_ai_report())).errors == []


# --------------------------------------------------------------------------- sections


def test_header_shows_the_repository(page: str, report: AnalysisReport) -> None:
    doc = _parse(page).root
    full_name = report.repo.full_name

    assert full_name in doc.find("title").text
    h1 = doc.find("header").find("h1")
    assert h1.text == full_name
    assert h1.find("a").attrs["href"] == f"https://github.com/{full_name}"
    assert doc.find("p", cls="description").text == EVIL_DESCRIPTION


def test_health_card_shows_score_and_every_component(page: str, report: AnalysisReport) -> None:
    health = _parse(page).root.by_id("health")

    assert f"grade-{report.health.grade}" in health.classes
    assert health.find(cls="score").find("span", cls="value").text == f"{report.health.score}/100"
    assert health.find(cls="score").find("span", cls="grade").text.endswith(report.health.grade)
    items = health.find_all("li", cls="component")
    assert [li.find(cls="label").text for li in items] == [
        c.label for c in report.health.components
    ]
    for li, component in zip(items, report.health.components, strict=True):
        assert li.find(cls="detail").text == component.detail
        points = li.find(cls="points").text
        if component.score is None:
            assert "unmeasured" in li.classes
            assert points.startswith(DASH)
        else:
            assert points.startswith(f"{component.score:.0f} ")


def test_every_chart_has_a_container(page: str) -> None:
    doc = _parse(page).root

    containers = doc.find(cls="charts").find_all("div", cls="chart")
    assert [c.attrs["id"] for c in containers] == list(CHART_IDS)
    assert doc.find_all(cls="empty") == []
    assert list(_charts(page)) == list(CHART_IDS)


def test_metrics_table_has_every_area(page: str, report: AnalysisReport) -> None:
    table = _parse(page).root.by_id("metrics").find("table")

    groups = table.find_all("tbody")
    assert len(groups) == 5
    for group in groups:
        rows = group.find_all("tr")
        assert rows[0].find("th").attrs["scope"] == "rowgroup"
        assert all(len(row.find_all("td")) == 3 for row in rows[1:])
    values = _metric_values(_parse(page).root)
    assert values["Commits"] == f"{report.metrics.commit_activity.total:,}"
    assert values["Bus factor"] == str(report.metrics.bus_factor.value)


def test_ai_summary_card_follows_the_health_card() -> None:
    doc = _parse(render_html(_ai_report())).root
    card = doc.by_id("ai-summary")

    blocks = [e for e in doc.find("main").children if isinstance(e, Element)]
    assert [e.attrs.get("id") or e.tag for e in blocks[:4]] == [
        "header",
        "health",
        "ai-summary",
        "div",  # the charts grid
    ]
    assert card.find("h2").text == "AI summary"
    assert card.find("p", cls="overview").text == AI_SUMMARY.overview
    lists = {
        div.find("h3").text: [li.text for li in div.find_all("li")]
        for div in card.find(cls="ai-lists").find_all("div")
    }
    assert lists == {
        "Strengths": AI_SUMMARY.strengths,
        "Risks": AI_SUMMARY.risks,
        "Recommendations": AI_SUMMARY.recommendations,
    }
    notes = [p.text for p in card.find_all("p", cls="note")]
    assert notes[0].startswith("AI-generated, may be inaccurate")
    assert notes[-1] == "Generated by claude-test-1 · prompt v7"


def test_no_ai_summary_card_without_a_summary(page: str, report: AnalysisReport) -> None:
    assert report.ai_summary is None
    doc = _parse(page).root

    assert [e for e in doc.iter() if e.attrs.get("id") == "ai-summary"] == []
    assert all("ai-lists" not in (e.attrs.get("class") or "") for e in doc.iter())
    assert "AI-generated" not in page


def test_footer_shows_run_metadata(page: str) -> None:
    footer = _parse(page).root.find("footer")

    assert "API 4,870/5,000 left" in footer.text
    assert footer.find_all(cls="warning") == []


# --------------------------------------------------------------------------- chart data


def test_commit_chart_matches_weekly_activity(page: str, report: AnalysisReport) -> None:
    weeks = report.metrics.commit_activity.weeks
    (trace,) = _charts(page)["chart-commits"]["figure"]["data"]

    assert trace["x"] == [w.week_start.isoformat() for w in weeks]
    assert trace["y"] == [w.commits for w in weeks]
    assert sum(trace["y"]) == report.metrics.commit_activity.total


@pytest.mark.parametrize(
    ("chart_id", "field_name", "total"),
    [
        ("chart-pr-merge", "pr_merge_time", lambda r: r.metrics.pr_merge_time.count),
        ("chart-issue-age", "open_issue_age", lambda r: r.metrics.issue_ratio.still_open),
    ],
)
def test_histogram_matches_distribution(
    page: str,
    report: AnalysisReport,
    chart_id: str,
    field_name: str,
    total: Callable[[AnalysisReport], int],
) -> None:
    buckets = getattr(report.metrics.distributions, field_name)
    (trace,) = _charts(page)[chart_id]["figure"]["data"]

    assert trace["x"] == [b.label for b in buckets]
    assert trace["y"] == [b.count for b in buckets]
    assert sum(trace["y"]) == total(report)
    assert sum(1 for n in trace["y"] if n) >= 2  # the fixture spreads over several buckets


def test_author_chart_matches_distribution(page: str, report: AnalysisReport) -> None:
    dist = report.metrics.distributions.commit_authors
    (trace,) = _charts(page)["chart-authors"]["figure"]["data"]
    ticks = _charts(page)["chart-authors"]["figure"]["layout"]["yaxis"]["ticktext"]

    assert dist.other_commits > 0
    assert trace["x"] == [a.commits for a in dist.top] + [dist.other_commits]
    assert sum(trace["x"]) == dist.total_commits
    assert len(ticks) == len(dist.top) + 1
    assert ticks[-1] == f"Others ({dist.other_authors} authors)"
    long_tick = next(t for t in ticks if t.startswith(LONG_AUTHOR[:10]))
    assert len(long_tick) == 20
    assert long_tick.endswith("…")


# --------------------------------------------------------------------------- merge markers


def _merge_layout(report: AnalysisReport, median: float | None, p90: float | None) -> Any:
    """Layout of the time-to-merge chart with the median / p90 replaced."""
    stats = report.metrics.pr_merge_time.model_copy(
        update={"median_hours": median, "p90_hours": p90}
    )
    metrics = report.metrics.model_copy(update={"pr_merge_time": stats})
    page = render_html(report.model_copy(update={"metrics": metrics}))
    return _charts(page)["chart-pr-merge"]["figure"]["layout"]


def test_merge_markers_sit_inside_their_bucket(page: str, report: AnalysisReport) -> None:
    stats = report.metrics.pr_merge_time
    buckets = report.metrics.distributions.pr_merge_time
    layout = _charts(page)["chart-pr-merge"]["figure"]["layout"]
    values = (stats.median_hours, stats.p90_hours)

    assert [a["text"] for a in layout["annotations"]] == ["median 1.7d", "p90 3.3d"]
    for shape, note, hours in zip(layout["shapes"], layout["annotations"], values, strict=True):
        assert hours is not None
        i = next(
            i
            for i, b in enumerate(buckets)
            if b.lower_hours <= hours < (b.upper_hours or float("inf"))
        )
        assert i - 0.5 <= shape["x0"] < i + 0.5
        assert shape["x0"] == shape["x1"] == note["x"]
        assert (shape["xref"], shape["yref"]) == ("x", "paper")
        # Colours are theme variables, resolved by the page script on every redraw.
        assert shape["line"]["color"] == note["font"]["color"] == "--fg"


@pytest.mark.parametrize(
    ("median", "p90", "expected"),
    [
        (0.0, 0.5, [-0.5, 0.0]),  # first bucket [0, 1): its lower edge and its middle
        (24.0, 48.0, [2.5, 3.0]),  # 1-3d is bucket 3: [24, 72) -> [2.5, 3.5)
        (100.0, 5000.0, [3.5 + 28 / 96, 6.0]),  # open-ended 30d+ -> its centre
        (None, 1000.0, [6.0]),
        (2.0, None, [0.5 + 1 / 3]),
    ],
)
def test_merge_marker_positions(
    report: AnalysisReport, median: float | None, p90: float | None, expected: list[float]
) -> None:
    layout = _merge_layout(report, median, p90)

    assert [s["x0"] for s in layout["shapes"]] == pytest.approx(expected)
    assert [a["x"] for a in layout["annotations"]] == [s["x0"] for s in layout["shapes"]]
    names = [name for name, value in (("median", median), ("p90", p90)) if value is not None]
    assert [a["text"].split()[0] for a in layout["annotations"]] == names


def test_merge_markers_in_one_bucket_get_separate_label_rows(report: AnalysisReport) -> None:
    layout = _merge_layout(report, 30.0, 60.0)

    xs = [s["x0"] for s in layout["shapes"]]
    assert all(2.5 <= x < 3.5 for x in xs)  # both in 1-3d
    shifts = [a["yshift"] for a in layout["annotations"]]
    assert shifts[1] - shifts[0] >= 16  # one label row each: the labels cannot overlap
    assert layout["margin"]["t"] > max(shifts) + 8  # and the rows fit above the plot


def test_no_merge_markers_without_values(report: AnalysisReport) -> None:
    layout = _merge_layout(report, None, None)

    assert "shapes" not in layout
    assert "annotations" not in layout
    assert "margin" not in layout


def test_issue_age_chart_has_no_markers(page: str) -> None:
    assert "shapes" not in _charts(page)["chart-issue-age"]["figure"]["layout"]


# --------------------------------------------------------------------------- bus factor


def _author_note(page: str) -> str:
    """The note (subtitle) of the contributor chart card."""
    (section,) = [
        s
        for s in _parse(page).root.find_all("section")
        if s.attrs.get("aria-labelledby") == "chart-authors-title"
    ]
    return section.find("p", cls="note").text


def _author_bars(page: str) -> tuple[list[str], str]:
    """Bar colours of the contributor chart and the chart's note."""
    (trace,) = _charts(page)["chart-authors"]["figure"]["data"]
    return trace["marker"]["color"], _author_note(page)


def test_bus_factor_authors_are_highlighted(page: str, report: AnalysisReport) -> None:
    bus = report.metrics.bus_factor
    dist = report.metrics.distributions.commit_authors
    colors, note = _author_bars(page)
    (trace,) = _charts(page)["chart-authors"]["figure"]["data"]

    assert bus.value == 3
    assert colors == ["--c-authors"] * 3 + ["--c-dim"] * (len(dist.top) - 3) + ["--muted"]
    assert [a.author for a in dist.top[:3]] == [a.author for a in bus.top_authors]
    # Dimmed bars are light, so their percentage is drawn in the body text colour; the grey
    # "Others" bar uses the card colour so it stays readable in both themes.
    assert trace["insidetextfont"]["color"] == ["#ffffff"] * 3 + ["--fg"] * (len(dist.top) - 3) + [
        "--card"
    ]
    assert note.endswith(
        "Highlighted: 3 authors who made at least 50% of the commits (bus factor 3)"
    )


def test_bus_factor_of_one_is_singular() -> None:
    page = render_html(_authors_report({"alice": 5, "bob": 2, "carol": 1}))
    colors, note = _author_bars(page)

    assert colors == ["--c-authors", "--c-dim", "--c-dim"]
    assert note.endswith(
        "Highlighted: 1 author who made at least 50% of the commits (bus factor 1)"
    )


def test_bus_factor_beyond_the_listed_authors() -> None:
    """30 authors with one commit each: bus factor 15, but only 10 bars + "Others"."""
    report = _authors_report({f"dev{i:02}": 1 for i in range(30)})
    colors, note = _author_bars(render_html(report))

    assert report.metrics.bus_factor.value == 15
    assert colors == ["--c-authors"] * 10 + ["--muted"]  # "Others" stays muted
    assert note.endswith(
        "Bus factor 15: it takes 15 authors to reach 50% of the commits; "
        "all 10 listed here are highlighted"
    )


def test_no_bus_factor_note_without_commits() -> None:
    note = _author_note(render_html(_empty_report()))

    assert note == "Share of 0 non-bot commits in the window"


# --------------------------------------------------------------------------- accessibility


@pytest.mark.parametrize("make_report", [_full_report, _empty_report, _ai_report])
def test_ids_are_unique_and_every_card_is_labelled(
    make_report: Callable[[], AnalysisReport],
) -> None:
    doc = _parse(render_html(make_report())).root
    ids = [e.attrs["id"] for e in doc.iter() if "id" in e.attrs]

    assert len(ids) == len(set(ids))
    labelled = [e for e in doc.iter() if "aria-labelledby" in e.attrs]
    cards = [e for e in doc.iter() if "card" in e.classes or e.tag == "section"]
    assert cards
    assert all(card in labelled for card in cards)
    for element in labelled:
        heading = doc.by_id(str(element.attrs["aria-labelledby"]))
        assert heading.tag in {"h1", "h2"}
        assert heading in element.iter()  # the card's own heading


def test_chart_containers_are_images_with_a_text_alternative(
    page: str, report: AnalysisReport
) -> None:
    containers = _parse(page).root.find_all("div", cls="chart")
    labels = {c.attrs["id"]: c.attrs["aria-label"] or "" for c in containers}

    assert len(containers) == len(CHART_IDS)
    assert all(c.attrs["role"] == "img" for c in containers)
    activity = report.metrics.commit_activity
    assert labels["chart-commits"].startswith(
        f"Commits per week: {activity.total} commits over {len(activity.weeks)} weeks, peak "
    )
    assert labels["chart-authors"].startswith("Commits per author: alice 8 (28%), bob 5 (17%)")
    assert EVIL_AUTHOR in labels["chart-authors"]  # plain text in an escaped attribute
    assert labels["chart-authors"].endswith("; bus factor 3")
    merge = report.metrics.distributions.pr_merge_time
    assert labels["chart-pr-merge"] == (
        "Histogram of time to merge, PRs per bucket: "
        + ", ".join(f"{b.label} {b.count}" for b in merge)
        + "; median 1.7d; p90 3.3d"
    )
    assert labels["chart-issue-age"].startswith("Histogram of open issue age, issues per bucket:")


# --------------------------------------------------------------------------- theme


def test_theme_button_is_in_the_header(page: str) -> None:
    header = _parse(page).root.find("header")
    button = header.by_id("theme-toggle")

    assert button.tag == "button"
    assert button.attrs["type"] == "button"  # a native button: focusable, Enter / Space
    assert button.attrs["aria-label"] == button.text == "Theme: system"
    assert re.search(r"@media print \{\s*\.theme-toggle \{ display: none; \}", page)


def test_saved_theme_is_applied_in_the_head_and_storage_errors_are_caught(page: str) -> None:
    head = _parse(page).root.find("head")
    script = head.find("script").text
    style = head.find("style").text

    assert script.index("try {") < script.index('localStorage.getItem("repopulse-theme")')
    assert "} catch (e) {}" in script
    assert 'setAttribute("data-theme", theme)' in script
    # The saved theme is applied before the stylesheet, so the page never flashes.
    assert page.index("<script>") < page.index("<style>")
    assert ':root:not([data-theme="light"])' in style
    assert ':root[data-theme="dark"]' in style


def test_theme_button_storage_access_is_guarded(page: str) -> None:
    """Every ``localStorage`` call sits inside ``try``: blocked storage must not throw."""
    script = _parse(page).root.find("body").find_all("script")[-1].text

    calls = [m.start() for m in re.finditer(r"localStorage\.", script)]
    assert len(calls) == 2  # removeItem / setItem
    start, end = script.index("try {"), script.index("} catch (e) {}")
    assert all(start < call < end for call in calls)
    assert 'getElementById("theme-toggle")' in script


# --------------------------------------------------------------------------- offline


def test_no_external_resources(page: str) -> None:
    for element in _parse(page).root.iter():
        src = element.attrs.get("src") or ""
        assert not src.startswith(("http://", "https://")), element
        if element.tag == "link":
            href = element.attrs.get("href") or ""
            assert not href.startswith(("http://", "https://")), element


def test_plotly_is_inlined(page: str, plotly_js: str) -> None:
    scripts = _parse(page).root.find("body").find_all("script")

    assert len(plotly_js) > 100_000
    assert page.count(plotly_js) == 1
    assert scripts[0].attrs == {}
    assert scripts[0].text == plotly_js


# --------------------------------------------------------------------------- security


def test_untrusted_text_is_escaped(page: str) -> None:
    assert "<script>alert(1)" not in page
    assert EVIL_AUTHOR not in page
    assert "<img" not in page.lower().replace("&lt;img", "")

    doc = _parse(page).root
    assert doc.find_all("img") == []
    assert doc.find("p", cls="description").text == EVIL_DESCRIPTION
    bus_factor_row = next(
        tr for tr in doc.by_id("metrics").find_all("tr") if "Bus factor" in tr.text
    )
    assert EVIL_AUTHOR in bus_factor_row.text  # shown as text, not markup


def test_untrusted_text_cannot_close_the_script_block(page: str, plotly_js: str) -> None:
    scripts = _parse(page).root.find_all("script")

    assert len(scripts) == 3  # theme (head), plotly.js, charts
    assert page.lower().count("<script") == 3
    assert page.lower().count("</script") == 3
    for script in (scripts[0], scripts[2]):
        assert script.text.strip().startswith("(function () {")
        assert script.text.strip().endswith("})();")
    assert "</" not in _charts_json(page)


def test_untrusted_author_is_escaped_for_plotly(page: str) -> None:
    """Plotly renders ``<...>`` in labels as markup, so names are HTML-escaped in the JSON."""
    figure = _charts(page)["chart-authors"]["figure"]

    assert EVIL_AUTHOR not in json.dumps(figure)
    assert "&lt;img src=x onerror=alert(1)&gt;" in figure["data"][0]["customdata"]


def test_untrusted_ai_summary_is_escaped() -> None:
    """The summary is model output: every field is shown as text, never as markup."""
    evil_script = "Fine </script><script>alert(1)</script> & done"
    summary = AI_SUMMARY.model_copy(
        update={
            "overview": evil_script,
            "strengths": [EVIL_AUTHOR, "ok"],
            "risks": ['" onmouseover="alert(1)', "<b>bold</b>"],
            "recommendations": ["{{ 7 * 7 }}", "ok"],
            "model": "<script>alert(2)</script>",
            "prompt_version": EVIL_AUTHOR,
        }
    )
    page = render_html(_ai_report(summary))
    parsed = _parse(page)
    card = parsed.root.by_id("ai-summary")

    assert parsed.errors == []
    assert "<script>alert" not in page
    assert EVIL_AUTHOR not in page
    assert parsed.root.find_all("img") == []
    assert card.find_all("b") == []
    assert len(parsed.root.find_all("script")) == 3  # theme, plotly.js, charts
    assert all("onmouseover" not in e.attrs for e in parsed.root.iter())
    assert card.find("p", cls="overview").text == evil_script
    items = [li.text for li in card.find_all("li")]
    assert items[:2] == [EVIL_AUTHOR, "ok"]
    assert '" onmouseover="alert(1)' in items
    assert "<b>bold</b>" in items
    assert "{{ 7 * 7 }}" in items  # not evaluated by Jinja
    generated = card.find("p", cls="generated").text
    assert generated == f"Generated by <script>alert(2)</script> · prompt v{EVIL_AUTHOR}"


# --------------------------------------------------------------------------- empty data


def test_empty_report_shows_no_data_messages() -> None:
    page = render_html(_empty_report())
    doc = _parse(page).root

    assert len(doc.find(cls="charts").find_all("p", cls="empty")) == 4
    assert doc.find_all("div", cls="chart") == []
    assert _charts_json(page) == "[]"
    assert doc.find_all("p", cls="description") == []
    assert len(doc.find("header").find_all(cls="warning")) == 1  # archived
    footer = doc.find("footer")
    assert "all responses cached" in footer.text
    assert "no GITHUB_TOKEN" in footer.find(cls="warning").text


def test_empty_report_shows_dash_for_unmeasured_values() -> None:
    report = _empty_report()
    doc = _parse(render_html(report)).root

    values = _metric_values(doc)
    for metric in ("Time to merge", "First review wait", "First response", "Latest"):
        assert values[metric] == DASH
    assert values["New contributors"] == DASH
    unmeasured = doc.by_id("health").find_all("li", cls="unmeasured")
    assert len(unmeasured) == sum(c.score is None for c in report.health.components) > 0
    assert all(li.find(cls="points").text.startswith(DASH) for li in unmeasured)
    assert "%" in doc.by_id("health").find("p", cls="note").text  # partial coverage note


def test_weekly_trend_without_weeks_shows_dash() -> None:
    """Defensive path: a zero-length activity series (not produced by the engine today)."""
    report = _empty_report()
    activity = report.metrics.commit_activity.model_copy(update={"weeks": ()})
    metrics = report.metrics.model_copy(update={"commit_activity": activity})

    page = render_html(report.model_copy(update={"metrics": metrics}))

    assert _metric_values(_parse(page).root)["Weekly trend"] == DASH


# --------------------------------------------------------------------------- determinism


def test_rendering_is_deterministic(page: str, report: AnalysisReport) -> None:
    assert render_html(report) == page
    assert render_html(_full_report()) == page


def test_json_round_trip_renders_identically(page: str, report: AnalysisReport) -> None:
    restored = AnalysisReport.model_validate_json(report.model_dump_json())

    assert render_html(restored) == page


# --------------------------------------------------------------------------- snapshot


class HtmlSnapshotExtension(SingleFileSnapshotExtension):
    """One ``.html`` file per snapshot, so the diff is readable and the file opens offline."""

    _write_mode = WriteMode.TEXT
    file_extension = "html"


def test_html_snapshot(page: str, plotly_js: str, snapshot: SnapshotAssertion) -> None:
    assert page.count(plotly_js) == 1
    stable = page.replace(plotly_js, PLOTLY_PLACEHOLDER)

    assert len(stable.encode()) < 100_000
    assert stable == snapshot.use_extension(HtmlSnapshotExtension)


def test_html_snapshot_with_ai_summary(plotly_js: str, snapshot: SnapshotAssertion) -> None:
    page = render_html(_ai_report())
    stable = page.replace(plotly_js, PLOTLY_PLACEHOLDER)

    assert stable == snapshot.use_extension(HtmlSnapshotExtension)

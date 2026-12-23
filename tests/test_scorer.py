from datetime import timedelta

import pytest

from radar.config import parse_config
from radar.models import ReadmeInfo, StarSnapshot
from radar.scorer import (
    activity_ratio,
    docs_ratio,
    license_ratio,
    risk_deduction,
    score_repo,
    star_velocity,
    tech_stack_ratio,
    tier_of,
    velocity_ratio,
)

from .conftest import NOW, TODAY, candidate

STACK = parse_config(
    {
        "tech_stack": {
            "languages": ["python"],
            "topics": ["a", "b", "c", "d"],
            "keywords": ["mcp", "agent", "cli"],
        }
    }
)[0]


@pytest.mark.parametrize(
    ("changes", "ratio"),
    [
        ({}, 0),
        ({"language": "Python"}, 0.4),
        ({"language": "Go"}, 0),
        ({"topics": ["A"]}, 0.4 / 3),
        ({"topics": ["a", "b", "c"]}, 0.4),
        ({"topics": ["a", "b", "c", "d"]}, 0.4),
        ({"description": "An MCP server"}, 0.1),
        ({"full_name": "x/mcp-agent", "description": "cli"}, 0.2),
        ({"full_name": "agent/other"}, 0),
    ],
)
def test_tech_stack(changes, ratio):
    assert tech_stack_ratio(candidate(**changes), STACK)[0] == pytest.approx(ratio)


@pytest.mark.parametrize(
    ("days", "ratio"),
    [(0, 0.7), (2, 0.7), (3, 0.55), (7, 0.55), (8, 0.35), (30, 0.35), (31, 0.15), (90, 0.15), (91, 0)],
)
def test_activity_by_last_push(days, ratio):
    assert activity_ratio(candidate(pushed_at=NOW - timedelta(days=days)), TODAY)[0] == pytest.approx(ratio)


@pytest.mark.parametrize(
    ("changes", "ratio"),
    [
        ({"open_issues_count": 1}, 0.85),
        ({"open_issues_count": 200}, 0.85),
        ({"open_issues_count": 201}, 0.7),
        ({"has_wiki": True}, 0.85),
        ({"homepage": "https://example.com", "open_issues_count": 9}, 1.0),
        ({"is_archived": True, "has_wiki": True}, 0),
    ],
)
def test_activity_extras(changes, ratio):
    assert activity_ratio(candidate(**changes), TODAY)[0] == pytest.approx(ratio)


def test_velocity_since_creation_and_since_the_last_scan():
    repo = candidate(stargazers_count=100)
    assert star_velocity(repo, TODAY, None)[0] == 10
    per_day, why = star_velocity(repo, TODAY, StarSnapshot(stars=40, days_ago=3))
    assert per_day == 20 and "近 3 天" in why
    assert star_velocity(repo, TODAY, StarSnapshot(stars=300, days_ago=1))[0] == 0
    assert star_velocity(candidate(stargazers_count=7, created_at=NOW), TODAY, None)[0] == 7


def test_velocity_scale():
    assert velocity_ratio(0) == 0
    assert velocity_ratio(50) == pytest.approx(1)
    assert velocity_ratio(5000) == 1
    assert 0.4 < velocity_ratio(5) < 0.5


@pytest.mark.parametrize(
    ("spdx", "ratio"),
    [
        ("MIT", 1),
        ("Apache-2.0", 1),
        ("Unlicense", 1),
        ("MPL-2.0", 0.6),
        ("LGPL-3.0", 0.6),
        ("EPL-2.0", 0.6),
        ("GPL-3.0", 0.4),
        ("AGPL-3.0", 0.4),
        ("CC0-1.0", 0.3),
        ("NOASSERTION", 0.2),
        (None, 0),
    ],
)
def test_license(spdx, ratio):
    assert license_ratio(spdx)[0] == ratio


@pytest.mark.parametrize(
    ("changes", "readme", "ratio"),
    [
        ({}, None, 0),
        ({"description": "x" * 19}, None, 0),
        ({"description": "x" * 20}, None, 0.3),
        ({"topics": ["a", "b", "c"]}, None, 0.2),
        ({"homepage": "https://example.com"}, None, 0.15),
        ({}, ReadmeInfo(False), 0),
        ({}, ReadmeInfo(True, 2047), 0.2),
        ({}, ReadmeInfo(True, 2048), 0.35),
    ],
)
def test_docs(changes, readme, ratio):
    assert docs_ratio(candidate(**changes), readme)[0] == pytest.approx(ratio)


@pytest.mark.parametrize(
    ("changes", "points"),
    [
        ({}, 0),
        ({"is_archived": True}, 30),
        ({"is_fork": True}, 10),
        ({"stargazers_count": 499}, 0),
        ({"stargazers_count": 500}, 5),
        ({"stargazers_count": 500, "license_spdx": "MIT"}, 0),
        ({"stargazers_count": 1000, "license_spdx": "MIT", "created_at": NOW - timedelta(days=3)}, 5),
        ({"stargazers_count": 1000, "license_spdx": "MIT", "created_at": NOW - timedelta(days=4)}, 0),
        ({"topics": []}, 5),
        ({"open_issues_count": 1001, "pushed_at": NOW - timedelta(days=91)}, 5),
        ({"open_issues_count": 1001}, 0),
        ({"is_archived": True, "is_fork": True, "topics": []}, 40),
    ],
)
def test_risk(changes, points):
    deducted, reasons = risk_deduction(candidate(**changes), TODAY)
    assert deducted == points and bool(reasons) == bool(points)


def test_score_adds_up_and_explains_itself(config):
    repo = candidate(language="Python", license_spdx="MIT", description="An agent for everyday work")
    item = score_repo(repo, config, TODAY, readme=ReadmeInfo(True, 5000))
    # 0.4 + 0.1 of 30, 0.7 of 20, no stars, all of 10, 0.3 + 0.35 of 10
    assert item.breakdown == {
        "tech_stack": 15,
        "activity": 14,
        "star_velocity": 0,
        "license": 10,
        "docs": 6.5,
        "risk": 0,
    }
    assert item.score == 46 and item.tier == "skip" and not item.docs_partial
    assert "語言 Python 命中" in item.reasons and "MIT 授權" in item.reasons


def test_score_stays_between_0_and_100(config):
    assert score_repo(candidate(is_archived=True, topics=[]), config, TODAY).score == 0
    config.scoring.license = 500
    assert score_repo(candidate(license_spdx="MIT"), config, TODAY).score == 100


def test_weights_scale_their_own_part(config):
    config.scoring.tech_stack = 50
    assert score_repo(candidate(language="Python"), config, TODAY).breakdown["tech_stack"] == 20


def test_tiers(config):
    assert [tier_of(s, config.report) for s in (54, 55, 69, 70)] == ["skip", "watch", "watch", "recommend"]


def test_readme_not_looked_up_is_marked(config):
    assert score_repo(candidate(), config, TODAY).docs_partial

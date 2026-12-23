import pytest

from radar.config import Dedupe
from radar.scorer import score_repo
from radar.seen import History, SeenStore, cooldown

from .conftest import TODAY, candidate, day


@pytest.fixture
def store():
    s = SeenStore(":memory:")
    yield s
    s.close()


@pytest.fixture
def item(config):
    def make(score=80, stars=100, name="Acme/Widget"):
        scored = score_repo(candidate(full_name=name, stargazers_count=stars), config, TODAY)
        scored.score = score
        return scored

    return make


KEY = "acme/widget"


def test_never_seen(store):
    assert store.history(KEY, TODAY) == History()


def test_the_next_day_knows_yesterday(store, item):
    store.record([item(80, 100)], {KEY}, day("2026-12-22"))
    past = store.history(KEY, TODAY)
    assert not past.is_new and past.reported == day("2026-12-22")
    assert (past.reported_score, past.reported_stars) == (80, 100)
    assert (past.snapshot.stars, past.snapshot.days_ago) == (100, 1)


def test_the_same_day_decides_as_the_first_run_did(store, item):
    store.record([item(60, 50)], {KEY}, day("2026-12-20"))
    before = store.history(KEY, TODAY)
    store.record([item(80, 100)], {KEY}, TODAY)
    store.record([item(81, 101)], {KEY}, TODAY)
    assert store.history(KEY, TODAY) == before
    row = store.rows()[0]
    assert (row.times_reported, row.last_score, row.last_stars) == (2, 81, 101)


def test_first_day_twice_is_still_new(store, item):
    store.record([item()], {KEY}, TODAY)
    assert store.history(KEY, TODAY) == History()


def test_a_second_run_that_no_longer_lists_it_takes_the_report_back(store, item):
    store.record([item()], {KEY}, TODAY)
    store.record([item()], set(), TODAY)
    row = store.rows()[0]
    assert row.last_reported is None and row.times_reported == 0


def test_not_listed_is_seen_but_not_reported(store, item):
    store.record([item(80, 100)], {KEY}, day("2026-12-01"))
    store.record([item(85, 150)], set(), day("2026-12-10"))
    past = store.history(KEY, TODAY)
    assert past.reported == day("2026-12-01") and past.reported_stars == 100
    assert past.snapshot.stars == 150


@pytest.mark.parametrize(
    ("score", "stars", "reported", "suppressed", "why"),
    [
        (80, 100, None, False, None),
        (80, 100, "2026-12-22", True, None),
        (80, 100, "2026-11-24", True, None),
        (80, 100, "2026-11-23", False, None),
        (84, 100, "2026-12-22", True, None),
        (85, 100, "2026-12-22", False, "分數從 70 升到 85（+15）"),
        (80, 119, "2026-12-22", True, None),
        (80, 120, "2026-12-22", False, "star 從 60 成長到 120（2.0 倍）"),
    ],
)
def test_cooldown(item, score, stars, reported, suppressed, why):
    past = History(reported=day(reported) if reported else None, reported_score=70, reported_stars=60)
    assert cooldown(item(score, stars), past, Dedupe(), TODAY) == (suppressed, why)


def test_a_slow_climb_adds_up(store, item):
    for n, date_ in enumerate(["2026-12-20", "2026-12-21", "2026-12-22"]):
        store.record([item(60 + 5 * n, 100)], {KEY} if n == 0 else set(), day(date_))
    assert cooldown(item(75, 100), store.history(KEY, TODAY), Dedupe(), TODAY)[1]


def test_no_stars_before_is_not_growth(item):
    past = History(reported=day("2026-12-22"), reported_score=80, reported_stars=0)
    assert cooldown(item(80, 5), past, Dedupe(), TODAY) == (True, None)


def test_prune(store, item):
    store.record([item(name="old/one")], set(), day("2026-06-01"))
    store.record([item(name="new/one")], set(), day("2026-12-01"))
    assert store.prune(TODAY, 180) == 1
    assert [r.repo_key for r in store.rows()] == ["new/one"]

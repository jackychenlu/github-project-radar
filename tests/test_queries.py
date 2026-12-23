from radar.config import parse_config
from radar.queries import Query, build_queries

from .conftest import TODAY


def build(**stack):
    return build_queries(parse_config({"tech_stack": stack})[0], TODAY)


def test_new_by_language_then_topic_then_active():
    queries = build(languages=["Python", "Go"], topics=["llm", "mcp"])
    assert [(q.kind, q.q.split()[-1]) for q in queries] == [
        ("new", "language:Python"),
        ("new", "language:Go"),
        ("new", "topic:llm"),
        ("new", "topic:mcp"),
        ("active", "language:Python"),
        ("active", "language:Go"),
    ]


def test_the_whole_query():
    new, active = build(languages=["Python"])
    assert new.q == "created:>=2026-12-09 stars:>=20 fork:false archived:false language:Python"
    assert active.q == "pushed:>=2026-12-16 stars:>=20 fork:false archived:false language:Python"
    assert (new.sort, active.sort) == ("stars", "updated")
    assert new.path.startswith("/search/repositories?q=created%3A%3E%3D2026-12-09+")
    assert new.path.endswith("&sort=stars&order=desc&per_page=50")


def test_no_language_searches_all_of_them():
    assert ["language" in q.q for q in build()] == [False, False]


def test_forks_and_archived_can_be_included():
    config = parse_config({"scan": {"exclude_forks": False, "exclude_archived": False}})[0]
    assert build_queries(config, TODAY)[0].q == "created:>=2026-12-09 stars:>=20"


def test_same_search_written_differently_is_kept_once():
    assert len(build(languages=["Python", "python"], topics=["LLM", "llm "])) == 3
    assert Query("new", "a:1  B:2", "stars").identity == Query("new", "b:2 a:1", "stars").identity


def test_names_with_spaces_are_quoted():
    assert build(languages=["Jupyter Notebook"])[0].q.endswith('language:"Jupyter Notebook"')

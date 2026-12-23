from pathlib import Path

import pytest

from radar.config import Config, ConfigError, load_config, parse_config, template


def test_empty_file_gives_the_defaults():
    config, warnings = parse_config(None)
    assert config == Config() and warnings == []


def test_template_is_valid_and_matches_the_example_in_the_repo(tmp_path):
    path = tmp_path / "radar.yaml"
    path.write_text(template(), encoding="utf-8")
    config, warnings = load_config(path)
    assert warnings == [] and config.tech_stack.languages == ["Python", "TypeScript"]
    config.tech_stack = Config().tech_stack
    assert config == Config(), "the template shows the defaults"
    assert (Path(__file__).parent.parent / "radar.example.yaml").read_text(encoding="utf-8") == template()


def test_every_template_field_has_a_comment():
    fields = [line for line in template().splitlines() if line.startswith("  ")]
    assert fields and all("#" in line for line in fields)


def test_unknown_fields_only_warn():
    config, warnings = parse_config({"scna": {}, "scan": {"min_star": 5}})
    assert config == Config()
    assert [w.split(":")[0] for w in warnings] == ["scna", "scan.min_star"]


@pytest.mark.parametrize(
    ("raw", "path"),
    [
        ({"budget": {"max_search_requests_per_run": "20"}}, "budget.max_search_requests_per_run"),
        ({"budget": {"max_search_requests_per_run": True}}, "budget.max_search_requests_per_run"),
        ({"scan": {"created_within_days": 0}}, "scan.created_within_days"),
        ({"scan": {"pushed_within_days": 91}}, "scan.pushed_within_days"),
        ({"scan": {"exclude_forks": "no thanks"}}, "scan.exclude_forks"),
        ({"scoring": {"docs": -1}}, "scoring.docs"),
        ({"scoring": {"docs": float("nan")}}, "scoring.docs"),
        ({"tech_stack": {"languages": "Python"}}, "tech_stack.languages"),
        ({"tech_stack": {"topics": [1]}}, "tech_stack.topics"),
        ({"paths": {"state_dir": ""}}, "paths.state_dir"),
        ({"report": {"watch_threshold": 80}}, "report.watch_threshold"),
        ({"report": []}, "report"),
    ],
)
def test_bad_values_name_the_field(raw, path):
    with pytest.raises(ConfigError, match=f"- {path}: "):
        parse_config(raw)


def test_all_problems_are_listed_at_once():
    with pytest.raises(ConfigError) as e:
        parse_config({"scan": {"min_stars": -1}, "scoring": {"docs": "x"}})
    assert "scan.min_stars" in str(e.value) and "scoring.docs" in str(e.value)


@pytest.mark.parametrize("text", ["a: [", "- just\n- a list"])
def test_broken_files(tmp_path, text):
    path = tmp_path / "radar.yaml"
    path.write_text(text)
    with pytest.raises(ConfigError):
        load_config(path)


def test_missing_file_says_what_to_do(tmp_path):
    with pytest.raises(ConfigError, match="radar init"):
        load_config(tmp_path / "none.yaml")


@pytest.mark.parametrize(
    ("weights", "threshold", "says"),
    [
        ({}, 70, None),
        ({"tech_stack": 5}, 70, "不會有任何推薦"),
        ({"tech_stack": 5}, 50, None),
        ({"tech_stack": 15}, 70, "幾乎要滿分"),
        ({"tech_stack": 10}, 70, "70 分"),
        ({"tech_stack": 40}, 70, None),
        ({"tech_stack": 60}, 70, "超過 100"),
    ],
)
def test_weights_that_do_not_fit_the_thresholds(weights, threshold, says):
    report = {"recommend_threshold": threshold, "watch_threshold": 40}
    _, warnings = parse_config({"scoring": weights, "report": report})
    assert (says is None and warnings == []) or (len(warnings) == 1 and says in warnings[0])

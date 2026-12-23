import json

import httpx
import pytest

from radar import cli
from radar.github_client import GitHubClient

from .conftest import NOW, FakeGitHub, api_repo, search_answer


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "secret-token-value")
    monkeypatch.setattr(cli, "_now", lambda: NOW)
    return tmp_path


@pytest.fixture
def github(monkeypatch):
    """cli talks to this instead of GitHub."""

    def use(answer):
        fake = FakeGitHub(answer)

        def client(*args, **kwargs):
            kwargs.update(transport=httpx.MockTransport(fake), now=lambda: NOW, sleep=lambda s: None)
            return GitHubClient(*args, **kwargs)

        monkeypatch.setattr(cli, "GitHubClient", client)
        return fake

    return use


def good(request, count):
    if request.method == "HEAD":
        return httpx.Response(200, headers={"content-length": "5000"})
    return search_answer(api_repo())


def test_init_does_not_overwrite(home, capsys):
    assert cli.main(["init"]) == 0
    (home / "radar.yaml").write_text("scan: {}\n")
    assert cli.main(["init"]) == 1
    assert (home / "radar.yaml").read_text() == "scan: {}\n" and "已經存在" in capsys.readouterr().err


def test_run_writes_both_reports_and_no_token(home, github, capsys):
    github(good)
    cli.main(["init"])
    assert cli.main(["run"]) == 0
    text = (home / "reports/2026-12-23.md").read_text(encoding="utf-8")
    data = json.loads((home / "reports/2026-12-23.json").read_text(encoding="utf-8"))
    assert "acme/widget" in text and data["recommended"][0]["repo"]["full_name"] == "acme/widget"
    out = capsys.readouterr()
    for path in home.rglob("*"):
        assert path.is_dir() or b"secret-token-value" not in path.read_bytes()
    assert "secret-token-value" not in out.out + out.err
    assert not list(home.rglob("*.part"))


def test_rate_limit_exits_2_with_a_report(home, github, capsys):
    fake = github(lambda r, n: httpx.Response(429))
    cli.main(["init"])
    assert cli.main(["run"]) == 2
    assert (home / "reports/2026-12-23.md").read_text(encoding="utf-8").startswith("⚠️ Partial report: ")
    assert len(fake.requests) == 1 and "Partial report" in capsys.readouterr().err


def test_dry_run_sends_and_writes_nothing(home, github, capsys, monkeypatch):
    fake = github(good)
    cli.main(["init"])
    assert cli.main(["run", "--dry-run"]) == 0
    monkeypatch.delenv("GITHUB_TOKEN")
    assert cli.main(["run", "--dry-run"]) == 0
    assert "5/6 條查詢" in capsys.readouterr().out
    assert fake.requests == [] and [p.name for p in home.iterdir()] == ["radar.yaml"]


def test_offline_remakes_the_report(home, github):
    github(good)
    cli.main(["init"])
    cli.main(["run"])
    (home / "reports/2026-12-23.md").unlink()
    fake = github(good)
    assert cli.main(["run", "--offline"]) == 0
    text = (home / "reports/2026-12-23.md").read_text(encoding="utf-8")
    assert "acme/widget" in text and "離線模式" in text and fake.requests == []


@pytest.mark.parametrize("answer", [httpx.Response(401), httpx.ConnectError("down")])
def test_a_run_that_got_nothing_keeps_the_earlier_report(home, github, answer):
    cli.main(["init"])
    (home / "reports").mkdir()
    (home / "reports/2026-12-23.md").write_text("earlier")
    github(lambda r, n: answer)
    assert cli.main(["run"]) == 1
    assert (home / "reports/2026-12-23.md").read_text() == "earlier"


def test_without_a_token_it_warns_and_goes_on(home, github, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN")
    fake = github(good)
    cli.main(["init"])
    assert cli.main(["run"]) == 0
    assert "GITHUB_TOKEN" in capsys.readouterr().err
    assert all("authorization" not in r.headers for r in fake.requests)
    assert "未認證模式" in (home / "reports/2026-12-23.md").read_text(encoding="utf-8")


def test_bad_settings_send_nothing(home, github, capsys):
    fake = github(good)
    (home / "radar.yaml").write_text("scan: {min_stars: many}\nother: 1\n")
    assert cli.main(["run"]) == 1
    assert "scan.min_stars" in capsys.readouterr().err and fake.requests == []


def test_broken_database_is_kept(home, github, capsys):
    github(good)
    cli.main(["init"])
    (home / "state").mkdir()
    (home / "state/seen.db").write_text("this is not a database, not at all")
    assert cli.main(["run"]) == 1
    assert "備份" in capsys.readouterr().err
    assert (home / "state/seen.db").read_text().startswith("this is not")


def test_folder_that_cannot_be_written(home, github, capsys):
    fake = github(good)
    cli.main(["init"])
    (home / "reports").write_text("a file, not a folder")
    assert cli.main(["run"]) == 1
    assert "不能寫入 reports" in capsys.readouterr().err and fake.requests == []


def test_seen_list_and_prune(home, github, capsys):
    cli.main(["init"])
    assert cli.main(["seen", "list"]) == 1
    github(good)
    cli.main(["run"])
    capsys.readouterr()
    assert cli.main(["seen", "list"]) == 0
    assert "acme/widget" in capsys.readouterr().out
    assert cli.main(["seen", "prune", "--older-than", "180d"]) == 0
    assert "刪除 0 筆" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["seen", "prune", "--older-than", "soon"])

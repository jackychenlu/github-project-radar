<div align="center">

<h1>github-project-radar 📡</h1>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=for-the-badge" alt="python: 3.11+">
  <img src="https://img.shields.io/badge/report-Markdown%20%C2%B7%20JSON-1f6feb?style=for-the-badge" alt="report: Markdown · JSON">
  <img src="https://img.shields.io/badge/telemetry-none-2c7a4b?style=for-the-badge" alt="telemetry: none">
  <img src="https://img.shields.io/badge/license-MIT-30363d?style=for-the-badge" alt="license: MIT">
</p>

<h3>English | <a href="README.md">繁體中文</a></h3>

Scan GitHub once a day for projects that are <b>new or suddenly active</b>, score them against <b>your own tech stack</b>,<br>
leave out what you've seen, and get a report in Markdown and JSON.

<br>

![The start of a real report: each project has its score, language, stars, licence, reasons and a score breakdown](docs/report.png)

<i>Reports are in Traditional Chinese. 推薦 is "recommended", 理由 is "reasons" and 評分明細 is the score breakdown.</i>

</div>

## Features 🎯

- [x] **Scores you can follow**: every project lists its points and the reasons, and you set the weights
- [x] **No repeats**: a project that was reported doesn't come back for 30 days, unless its score or stars grow a lot, and then the report says why
- [x] **Easy on the API**: one request at a time within a budget. At the first rate limit it stops at once, with no retries
- [x] **Honest about gaps**: the report ends with what was scanned, what wasn't, and why
- [x] **All data stays on your computer**: no telemetry, and the token is only read from an environment variable

## Requirements 📦

| You need | What for |
| :-- | :-- |
| Python 3.11 or later | Running it |
| [pipx](https://pipx.pypa.io/) | Installing it, since it isn't on PyPI yet |
| A GitHub token | Recommended. It needs no permissions, since only public data is read |

## Quick start 🚀

```bash
pipx install git+https://github.com/jackychenlu/github-project-radar

radar init                       # makes radar.yaml. Put in your own languages, topics and keywords
export GITHUB_TOKEN=your_token   # no permissions needed, only public data is read
radar run                        # the report is in reports/YYYY-MM-DD.md and .json
```

It works without a token too, but GitHub then allows very little, so only the first 5 queries run. If you have the GitHub CLI, you can use `GITHUB_TOKEN=$(gh auth token) radar run`.

To see what it would search for first, add `--dry-run`. It doesn't connect to the network or write any files:

![radar run --dry-run lists six queries and the estimated number of requests](docs/dry-run.png)

## How it works 🧭

```mermaid
flowchart LR
    Y["radar.yaml<br>languages, topics, keywords"] --> Q["Plan the queries"]
    Q --> G["GitHub search API<br>one request at a time"]
    G -->|"rate limit"| X["Stop at once<br>the report says what is missing"]
    G --> S["Score<br>six parts"]
    S --> D{"Seen in the<br>last 30 days?"}
    H["state/seen.db"] --> D
    D -->|"no, or it<br>grew a lot"| R["Recommended, worth watching"]
    D -->|"yes"| N["Skipped"]
    R --> F["Markdown and<br>JSON report"]
```

## Commands 🎮

| Command | What it does |
|---|---|
| `radar init` | Makes a config file. Leaves an existing one alone |
| `radar run` | Scans and writes the report. Run again on the same day, it uses the cache and doesn't search again |
| `radar run --dry-run` | Only lists the queries it would make, without the network or any files |
| `radar run --offline` | Makes the report again from the cache alone (queries include the date, so this only helps on the same day) |
| `radar seen list` | Lists the projects you've seen |
| `radar seen prune --older-than 180d` | Deletes records of projects that haven't come up for a long time |

All of them take `--config <path>`. Exit codes: `0` success, `1` error, `2` hit a rate limit, so the report is only partial.

## Scoring 📊

| Part | Default maximum | What it looks at |
|---|---|---|
| Tech stack | 30 | Language 40%, topics 40% (full at 3), keywords 20% (full at 2) |
| Activity | 20 | Recent pushes, people opening issues, a home page or wiki |
| Star growth | 20 | Stars gained per day on a log scale, full at 50. For projects seen before, the difference since the last scan |
| Licence | 10 | Full for MIT / Apache / BSD, lower for GPL, 0 without a licence |
| Docs | 10 | Description, topics, home page, README |
| Risk | up to −40 | Archived, a fork, a suspicious jump in stars, seemingly abandoned, and so on |

70 points or more is recommended, and 55 or more is worth watching. If you change the weights, keep an eye on their total. The default is 90. Too low, and nothing reaches the thresholds; over 100, and the top ones can't be told apart. You get a warning when you run it. Scores only reflect these public figures, not code quality or security, and stars can be bought, so look at a project yourself before you use it.

## Running it every day ⏰

- [examples/cron.txt](examples/cron.txt): on your own computer or server
- [examples/github-actions-daily.yml](examples/github-actions-daily.yml): with GitHub Actions

The only file you need to keep is `state/seen.db` (what was reported and when). `state/cache.db` is a cache, and it's fine to delete it.

## Limits ⚠️

- Each query only looks at the first 50 results. A popular language has tens of thousands of active projects a week. The report gives the total, so you know how much was missed.
- "Active projects" are sorted by GitHub's update time. You get the 50 updated most recently at that moment, not the 50 most worth seeing.
- GitHub search can't combine topics with OR, so every topic uses up one search.

## JSON format 📄

`schema_version` is currently 1. From here on, fields are only added, never renamed or removed. An incompatible change would raise the version and be noted here.

## FAQ 🤔

### ❓ The report is only partial

If the exit code is `2`, it hit GitHub's rate limit and stopped at once. Set `GITHUB_TOKEN`, or use fewer topics in `radar.yaml`.

### ❓ I ran it again on the same day, and nothing changed

On the same day it uses the cache and doesn't search again.

### ❓ A project never shows up

It may still be within its 30 days, or not among a query's first 50 results. `radar seen list` shows what you've seen.

### ❓ Is anything over 70 points worth using?

Not necessarily. Scores only reflect public figures, and stars can be bought. Look at a project yourself before you use it.

## Development 🛠️

```bash
uv sync
uv run pytest --cov=radar        # all offline, no token needed
uv run ruff check && uv run ruff format --check
```

These documents are in Chinese: [CONTRIBUTING.md](CONTRIBUTING.md) on how to contribute, [SPEC.md](SPEC.md) for the specification, and [CHANGELOG.md](CHANGELOG.md) for the version history.

## License 📝

[MIT](LICENSE)

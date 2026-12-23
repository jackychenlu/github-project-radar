# github-project-radar

每天掃一次 GitHub 上新出現和突然活躍的專案，依**你自己的技術棧**評分、去掉看過的，產出一份 Markdown 和 JSON 報告。

> **English:** A daily radar for new and newly active GitHub projects. It searches the official GitHub API, scores each
> repository against your own tech stack with explainable points, skips what it already showed you, and writes a
> Markdown and a JSON report. Requests go out one at a time inside a hard budget, and the first rate-limit answer stops
> the run. Reports are in Traditional Chinese.

## 特色

- **評分看得懂**：每個專案都列出各項得分與理由，權重自己調。
- **不重複洗版**：報告過的專案 30 天內不再出現，除非分數或 star 大幅成長，並寫明原因。
- **不會打爆 API**：一次一個請求、有預算上限；碰到限流立刻停，不重試。
- **不假裝完整**：報告最後列出掃了什麼、沒掃到什麼、為什麼。
- **資料都在本機**：沒有遙測，token 只從環境變數讀。

## 快速開始

需要 Python 3.11 以上。還沒有上架 PyPI，直接從 GitHub 安裝：

```bash
pipx install git+https://github.com/jackychenlu/github-project-radar

radar init                       # 產生 radar.yaml，改成你的語言、topics、關鍵字
export GITHUB_TOKEN=你的_token    # 不需要勾任何權限，只讀公開資料
radar run                        # 報告在 reports/YYYY-MM-DD.md 和 .json
```

沒有 token 也能跑，但 GitHub 給的額度很低，只會執行前 5 條查詢。已經裝了 GitHub CLI 的話，可以用 `GITHUB_TOKEN=$(gh auth token) radar run`。

## 報告長這樣

```markdown
### 1. acme/agent-kit — 79 分 🆕

An agent toolkit for developers

- Python · 500 stars（50/天） · MIT · 最近 push 2026-12-23
- 理由：
  - 語言 Python 命中
  - topics 命中：llm
  - 今天有 push
- 評分明細：技術棧 19/30 · 活躍 20/20 · 增速 20/20 · 授權 10/10 · 文件 10/10 · 風險 −0
```

（虛構範例，理由有刪減）

## 指令

| 指令 | 作用 |
|---|---|
| `radar init` | 產生設定檔，已存在就不動 |
| `radar run` | 掃描並寫報告；同一天重跑會用快取，不再搜尋 |
| `radar run --dry-run` | 只列出會做的查詢，不連網、不寫檔 |
| `radar run --offline` | 只用快取重做報告（查詢含日期，所以只對當天有用） |
| `radar seen list` | 列出看過的專案 |
| `radar seen prune --older-than 180d` | 刪掉很久沒出現的紀錄 |

都可以加 `--config 路徑`。結束碼：`0` 成功、`1` 錯誤、`2` 碰到限流，報告只有一部分。

## 評分

| 項目 | 預設滿分 | 看什麼 |
|---|---|---|
| 技術棧 | 30 | 語言 40%、topics 40%（3 個滿）、關鍵字 20%（2 個滿） |
| 活躍 | 20 | 最近 push、有人開 issue、有首頁或 wiki |
| star 增速 | 20 | 每天增加幾顆，對數計算，50 顆滿分；看過的專案改算和上次掃描的差 |
| 授權 | 10 | MIT／Apache／BSD 滿分，GPL 較低，沒有授權 0 分 |
| 文件 | 10 | 描述、topics、首頁、README |
| 風險 | 最多扣 40 | 封存、fork、異常暴增、疑似棄坑等 |

70 分以上推薦，55 分以上觀察。改權重時注意總和：預設是 90，總和太低會到不了門檻，超過 100 會分不出高下，執行時會警告。分數只反映這些公開數字，不代表程式碼品質或安全性，star 也可能是刷的，用之前請自己看過。

## 每天自動跑

- [examples/cron.txt](examples/cron.txt)：自己的電腦或伺服器
- [examples/github-actions-daily.yml](examples/github-actions-daily.yml)：GitHub Actions

要保存的只有 `state/seen.db`（冷卻紀錄）；`state/cache.db` 是快取，刪掉沒關係。

## 限制

- 每條查詢只看前 50 筆。熱門語言一週有上萬個活躍專案，報告會寫出總數，讓你知道漏了多少。
- 「活躍專案」依 GitHub 的更新時間排序，拿到的是執行當下最新更新的 50 個，不是最值得看的 50 個。
- GitHub 搜尋不支援用 OR 合併 topic，所以每個 topic 會用掉一次搜尋。

## JSON 格式

`schema_version` 目前是 1：之後只加欄位，不改名也不刪；要做不相容的改動會升版號並寫在這裡。

## 開發

```bash
uv sync
uv run pytest --cov=radar        # 全部離線，不需要 token
uv run ruff check && uv run ruff format --check
```

參與開發請看 [CONTRIBUTING.md](CONTRIBUTING.md)。規格在 [SPEC.md](SPEC.md)，版本紀錄在 [CHANGELOG.md](CHANGELOG.md)。授權：[MIT](LICENSE)。

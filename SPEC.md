# SPEC — github-project-radar 實作規格

本文件是給實作者（本地 Claude 或任何接手的人）的完整規格：照此實作即可，
不需要再做產品決策；若實作中發現規格有誤，先改本文件再改程式，兩者保持一致。

- 定位與功能總覽見 README.md。
- 硬原則（不可違反）：循序低併發、Search 預算上限、遇 429 立即停損不重試、
- 報告標示覆蓋範圍。任何「加速」都不得破壞這四條。

---

## 1. 技術棧建議

| 項目 | 選擇 | 理由 |
|---|---|---|
| 語言 | Python 3.11+ | CLI + 排程場景成熟、部署簡單（pipx / Actions 皆可） |
| HTTP | httpx（同步 client） | 同步 API 天然循序；timeout/headers 處理清楚。禁用 async 平行發請求 |
| 設定 | PyYAML + 自寫驗證（dataclass） | 設定檔給人手寫，YAML 較友善；不引入 pydantic 以減少相依 |
| 狀態儲存 | SQLite（標準庫 sqlite3） | seen＋快取同一檔案、免安裝服務、可查詢可備份 |
| CLI | argparse（標準庫） | 指令少，不需 click/typer |
| 測試 | pytest，HTTP 一律 mock（httpx.MockTransport） | 測試永不打真實 GitHub API |
| Lint/format | ruff | 單一工具搞定 |
| 打包 | pyproject.toml，entry point radar | pip install . / pipx install . 可用 |

相依上限：runtime 相依只允許 httpx、PyYAML 兩個。新增相依須在本文件說明理由。

Token 只從環境變數 GITHUB_TOKEN 讀取；無 token 時允許執行但須在報告標示
「未認證模式，配額極低（core 60/hr、search 10/min）」，且預算自動下修（§5.3）。
Token 絕不寫入 log、報告、快取或設定檔。

## 2. 目錄結構（實作後）

```text
github-project-radar/
├── README.md
├── SPEC.md
├── LICENSE
├── pyproject.toml
├── radar.example.yaml          # 設定範例（可 commit）
├── src/radar/
│   ├── __init__.py
│   ├── cli.py                  # argparse 入口：init / run / seen
│   ├── config.py               # 載入＋驗證 radar.yaml → Config dataclass
│   ├── queries.py              # 由 config 產生查詢清單、去重、排序
│   ├── scan.py                 # 一次執行的流程：掃描→評分→冷卻→組報告
│   ├── radar.example.yaml      # radar init 寫出的範本（和根目錄那份相同，有測試把關）
│   ├── github_client.py        # 唯一可發 HTTP 的模組（限流/快取/預算/停損都在這）
│   ├── cache.py                # ETag 快取（SQLite）
│   ├── seen.py                 # seen 清單＋冷卻判斷（SQLite）
│   ├── scorer.py               # 純函式評分（無 I/O）
│   ├── models.py               # RepoCandidate / ScoredRepo / RunReport 等 dataclass
│   └── report.py               # Markdown / JSON 產出（純函式：輸入資料→字串）
├── tests/
│   ├── golden/                 # 報告的標準輸出
│   ├── test_scorer.py
│   ├── test_queries.py
│   ├── test_github_client.py   # 預算、429 停損、ETag 304、循序性
│   ├── test_seen.py            # 冷卻期、重報條件
│   ├── test_report.py          # golden file
│   └── test_config.py
├── examples/
│   ├── cron.txt
│   └── github-actions-daily.yml
├── state/                      # 執行期產生，gitignore（seen.db / cache.db）
└── reports/                    # 執行期產生，gitignore（YYYY-MM-DD.md/.json）
```

規則：github_client.py 是全專案唯一 import httpx 的模組；其他模組不得發網路請求。
scorer.py、report.py 為純函式，方便測試與離線重產。

## 3. 設定檔 schema（radar.yaml）

```yaml
tech_stack:
  languages: [Python, TypeScript]     # GitHub language 名稱，大小寫不敏感比對
  topics: [llm, developer-tools]      # repo topics，完全比對（小寫）
  keywords: [mcp, agent]              # 出現在 name/description 的關鍵字（小寫子字串）
scan:
  created_within_days: 14             # 新專案時間窗（1–90）
  pushed_within_days: 7               # 活躍專案時間窗（1–90）
  min_stars: 20                       # star 下限（>=0）
  exclude_forks: true
  exclude_archived: true
budget:
  max_search_requests_per_run: 20     # 硬上限，超過即停掃該類查詢
  max_core_requests_per_run: 100      # enrichment 等 core 請求上限
  min_request_interval_seconds: 1.0   # 任兩請求最小間隔
  cache_ttl_hours: 20                 # 快取新鮮期；過期才發條件請求
dedupe:
  cooldown_days: 30                   # 冷卻期
  re_report_score_delta: 15           # 冷卻期內分數上升達此值可重報
  re_report_star_growth_ratio: 2.0    # 或 star 成長達此倍數可重報
scoring:                              # 權重，見 §6；總和不必=100，程式正規化說明見 §6.1
  tech_stack: 30
  activity: 20
  star_velocity: 20
  license: 10
  docs: 10
report:
  recommend_threshold: 70
  watch_threshold: 55
  max_recommended: 10
  max_watch: 20
paths:
  state_dir: state
  reports_dir: reports
```

驗證要求（config.py）：未知欄位警告但不失敗；型別錯誤、超出範圍、權重為負、
watch_threshold > recommend_threshold 等直接報錯並指出欄位路徑（如 budget.max_search_requests_per_run）。
缺欄位用上表預設值。權重總和不正規化，但總和超過 100、到不了 recommend_threshold，或要拿到九成以上才到得了時警告。
radar init 產生的範本須含每欄位的一行註解。

## 4. 掃描查詢設計（queries.py）

不用 trending 網頁爬取。用 Search API（GET /search/repositories）組合兩類查詢：

A. 新專案（抓「剛出現就紅」的）：

```text
created:>={today - created_within_days} stars:>={min_stars} fork:false archived:false
sort=stars order=desc
```

每個 language 各一條（language:{lang}），每個 topic 也各一條（topic:{t}）。沒設 language 時改為一條不限語言的查詢。

> 實測修正：GitHub 搜尋的 OR 不能用在 qualifier 上，`topic:a OR topic:b` 回 422，加括號則回 0 筆，所以 topic 不能合併成一條。

B. 活躍專案（抓「老專案突然活躍」）：

```text
pushed:>={today - pushed_within_days} stars:>={min_stars} fork:false archived:false
sort=updated order=desc
```

同樣依 language 分條。

規則：

1. 查詢產生後正規化去重（空白/大小寫/參數順序正規化後比對），重複只留一條。
2. 優先序：A 類 language 查詢 → A 類 topic 查詢 → B 類。預算不足時先砍 B 類，
   被砍的查詢寫入報告「未掃部分」。
3. 每條查詢只取第 1 頁（per_page=50）；不翻頁——雷達要的是當日新鮮面，
   翻頁吃配額又多半是已看過的。total_count 記錄進覆蓋範圍（知道漏了多少）。
4. 日期一律以執行當下 UTC 日期計算，報告標示查詢的實際日期字串。

## 5. GitHub client 與限流預防（github_client.py）

### 5.1 循序與間隔

- 同步循序發送；記錄上次請求時間，不足 min_request_interval_seconds 就 sleep 補齊。
- 禁止任何平行化（thread/asyncio.gather/多程序）。code review 時 grep 不到
- ThreadPool、asyncio、concurrent 即為通過。

### 5.2 快取（cache.py）

- 快取 key：正規化後的完整 URL（含 query）。存：response body、ETag、抓取時間、status。
- 未過 cache_ttl_hours：直接回快取，計入 cache_hits，不發請求。
- 已過期且有 ETag：發 If-None-Match；304 → 更新抓取時間、回舊 body、計入 cache_revalidated；
- 200 → 覆寫快取。
- 搜尋 API 的回應沒有 ETag（實測），過期後只能整份重抓；304 驗證只對 README 查詢有用。
- 查詢字串含日期，隔天就不會再用到，所以每次執行會清掉 3 天前（或 cache_ttl_hours，取較長者）的快取。
- 只快取 200；錯誤回應不快取（429 更不可快取成「結果」）。

### 5.3 預算

- 兩本帳：search_requests_used、core_requests_used，只計實際發出的請求（快取命中不計，
  304 照樣計入所屬的那本帳並標示為 revalidated——保守計帳，寧可少掃不可超打）。
- 發請求前檢查：達上限 → 拋 BudgetExhausted，由上層停止該類掃描並記錄未掃查詢。
- 未認證模式（無 GITHUB_TOKEN）：預算自動下修為 search ≤ 5、core ≤ 20（取設定值與此上限的較小者）。
- 讀取回應 header X-RateLimit-Remaining / X-RateLimit-Reset，寫入報告；
- 若 search remaining ≤ 2，主動停止後續 search（留 buffer，不打到見底）。

### 5.4 429 / secondary rate limit 停損（最重要）

- 收到 429，或 403 且 body/header 顯示 rate limit（X-RateLimit-Remaining: 0、有 Retry-After，
  或訊息含 "secondary rate limit" / "API rate limit exceeded"）：
    1. 立即停止所有後續請求（search 與 core 都停），拋 RateLimitStop；
    2. 不重試（不 sleep 後重打、不換 token、不降速續打）；
    3. 上層以已取得資料產出 partial 報告，報告首行標示
    4. ⚠️ Partial report: stopped due to rate limit at {time}, reset at {X-RateLimit-Reset}；
    5. process exit code = 2（與一般錯誤 1、成功 0 區分，讓排程能分辨）。
- 其他 4xx（422 查詢語法錯等）：記錄該查詢失敗原因、跳過該查詢、繼續其他查詢；
  失敗查詢列入報告未掃部分。422 不重試同一查詢。
- 5xx / 網路 timeout：該請求放棄、記錄、繼續；同一次執行內不重試。
  （下一天排程自然會再掃到；雷達不需要即時完整性。）
- 401（token 無效）：停止並報錯，exit 1；沒有任何一條查詢成功時也是，不覆寫當天已有的報告。
- 每請求 timeout 15 秒；User-Agent 設為 github-project-radar/{version}。

### 5.5 Enrichment（core 請求）

Search 回應已含評分所需多數欄位（language、topics、license、stars、pushed_at、
description、homepage、fork、archived）。只有「入圍者」（初評 ≥ watch_threshold）
才補查 README 存在與大小：HEAD /repos/{owner}/{repo}/readme（只讀 header 的
Content-Length/status，不下載全文；404 = 無 README）。Enrichment 同樣走預算與快取，
且依初評由高到低排序，預算用完就停，未補查者在報告標示 docs: not checked。
冷卻期內本來就不會進報告的 repo 不補查，省下預算。

## 6. 評分模型（scorer.py）

### 6.1 總則

```text
raw = tech_stack + activity + star_velocity + license + docs   # 各項上限 = 設定權重
score = clamp(round(raw - risk_deduction), 0, 100)
```

各子項先以「比例」（0.0–1.0）計算，再乘該項權重。如此調整權重不需改公式。
預設權重總和 90，風險扣分後 clamp 到 0–100；若使用者把權重調到總和 >100，
分數可能普遍偏高——報告須印出本次使用的權重，讓分數可解讀。評分必須可解釋：
每個 repo 附 score_breakdown（各項得分）與 reasons（人類可讀理由，如
「語言 Python 命中」「7 天內有 push」「MIT 授權」）。

### 6.2 技術棧符合（預設 30）

| 子項 | 比例 | 條件 |
|---|---|---|
| 語言 | 0.40 | language 在 tech_stack.languages 內 |
| Topics | 0.40 × min(命中數,3)/3 | repo topics 與 tech_stack.topics 交集數 |
| 關鍵字 | 0.20 × min(命中數,2)/2 | keywords 出現在 name+description（小寫子字串） |

### 6.3 活躍度（預設 20）

以 pushed_at 距今天數 d 計：d ≤ 2 → 0.70；d ≤ 7 → 0.55；d ≤ 30 → 0.35；
d ≤ 90 → 0.15；其餘 0。再加：open_issues_count 在 1–200 之間 +0.15（有人用、未失控）；
has_wiki 或 homepage 非空 +0.15（有在經營）。比例上限 1.0。
archived 直接活躍度 0 且觸發風險扣分（§6.7）。

### 6.4 star 增速（預設 20）

```text
age_days = max(1, today - created_at 的天數)
velocity = stargazers_count / age_days          # stars/day
ratio = min(1.0, log10(1 + velocity) / log10(1 + 50))   # 50 stars/day = 滿分
```

對數縮放避免爆紅專案把其他人壓到 0。v0.3 起若 seen 有歷史 star 快照，
改用「距上次快照的增速」並在 reasons 標示計算方式。

### 6.5 授權（預設 10）

依 license.spdx_id：MIT / Apache-2.0 / BSD-2-Clause / BSD-3-Clause / ISC / Unlicense → 1.0；
MPL-2.0 / LGPL-* / EPL-* → 0.6；GPL-* / AGPL-* → 0.4；其他已知授權 → 0.3；
無授權（null）→ 0；NOASSERTION → 0.2。

### 6.6 文件品質（預設 10）

description 非空且 ≥ 20 字元 +0.30；topics ≥ 3 個 +0.20；homepage 非空 +0.15；
README 存在 +0.20、大小 ≥ 2 KB 再 +0.15。未 enrichment（預算不足）時
README 兩子項以 0 計並標示 docs_partial: true，不得假設有 README。

### 6.7 風險扣分（0 ～ −40，不受權重設定影響）

| 條件 | 扣分 |
|---|---|
| archived | −30（且預設直接排除，見 scan.exclude_archived） |
| fork | −10（exclude_forks=true 時直接排除，不進評分） |
| 無授權且 stars ≥ 500 | −5（疑似搬運/授權不清） |
| 建立 ≤ 3 天且 stars ≥ 1000 | −5（異常暴增，標示待觀察；不武斷判定造假） |
| description 為空且 topics 為空 | −5 |
| open_issues_count > 1000 且 90 天無 push | −5（疑似棄坑） |

扣分總和下限 −40。每條扣分都要進 reasons，讓使用者能判斷扣得對不對。

### 6.8 分級

score >= recommend_threshold（預設 70）→ 推薦；>= watch_threshold（55）→ 觀察；
其餘不推薦。推薦清單依分數降序、截斷 max_recommended；被截斷者降入觀察清單並標示原因。

## 7. 資料模型（models.py）

```python
@dataclass
class RepoCandidate:  # Search API 回應正規化後
    full_name: str  # "owner/repo"，小寫正規化另存 key
    html_url: str
    description: str | None
    language: str | None
    topics: list[str]
    stargazers_count: int
    forks_count: int
    open_issues_count: int
    license_spdx: str | None
    created_at: datetime
    pushed_at: datetime
    homepage: str | None
    is_fork: bool
    is_archived: bool
    source_queries: list[str]  # 被哪些查詢掃到（去重合併）


@dataclass
class ScoredRepo:
    repo: RepoCandidate
    score: int
    breakdown: dict[str, float]  # tech_stack/activity/star_velocity/license/docs/risk
    reasons: list[str]
    tier: Literal["recommend", "watch", "skip"]
    is_new: bool  # 首次見到
    re_report_reason: str | None  # 冷卻期內重報的原因


@dataclass
class RunReport:
    date: str  # YYYY-MM-DD（UTC）
    generated_at: datetime
    partial: bool
    partial_reason: str | None
    coverage: Coverage  # 見 §8.2
    recommended: list[ScoredRepo]
    watch: list[ScoredRepo]
    skipped_count: int
    weights_used: dict[str, float]
```

SQLite schema（state/seen.db 與 state/cache.db 兩個檔案：前者要保存，後者隨時可刪）：

```sql
CREATE TABLE seen (
  repo_key TEXT PRIMARY KEY,        -- lower(full_name)
  first_seen TEXT NOT NULL,         -- ISO date
  last_seen TEXT NOT NULL,
  last_score INTEGER NOT NULL,      -- 最近一次掃描
  last_stars INTEGER NOT NULL,
  last_reported TEXT,               -- 最後一次進推薦/觀察清單的日期
  reported_score INTEGER,           -- 那次報告時的分數與 stars
  reported_stars INTEGER,
  times_reported INTEGER NOT NULL DEFAULT 0,
  base_seen TEXT,                   -- base_*：今天第一次執行之前的值
  base_stars INTEGER,
  base_reported TEXT,
  base_reported_score INTEGER,
  base_reported_stars INTEGER,
  base_times_reported INTEGER NOT NULL DEFAULT 0
);
```

```sql
CREATE TABLE http_cache (
  url TEXT PRIMARY KEY,
  etag TEXT,
  body TEXT NOT NULL,
  fetched_at TEXT NOT NULL          -- ISO datetime UTC
);
```

## 8. 去重、冷卻與報告

### 8.1 去重與冷卻（seen.py）

1. 同一輪內：多條查詢掃到同一 repo → 合併為一筆，source_queries 累積。
2. 跨輪：today - last_reported < cooldown_days → 預設不進報告清單
   （仍更新 last_seen/last_stars/last_score），除非：
   - score - reported_score >= re_report_score_delta，或
   - stars >= reported_stars * re_report_star_growth_ratio（reported_stars > 0 時）；

   重報時 re_report_reason 必須寫明觸發條件與數字。

   > 修正：原本和 last_score / last_stars 比，但它們每天都更新，慢慢成長的專案永遠達不到門檻，所以改和「上次報告時」比。
3. 從未進過清單（last_reported 為空）或冷卻已過 → 正常依分級進報告。
4. 進了推薦/觀察清單才更新 last_reported 與 times_reported；skip 的不算「報告過」，但仍寫入 seen（留 star 快照）。
5. 同一天重跑：以 base_*（今天第一次執行前的狀態）判斷冷卻與增速，否則第二次執行會把早上剛報告的全部抑制掉。
6. radar seen prune --older-than 180d：刪除 last_seen 超過天數的紀錄，印出刪除筆數。

### 8.2 覆蓋範圍（Coverage，報告必備）

```json
{
  "queries_planned": 12,
  "queries_executed": 10,
  "queries_skipped": [
    {"query": "pushed:>=2026-12-16 language:Go ...", "reason": "search budget exhausted"}
  ],
  "search_requests_used": 10,
  "core_requests_used": 23,
  "cache_hits": 4,
  "cache_revalidated": 6,
  "rate_limit_remaining": {"search": 18, "core": 4920},
  "candidates_found": 312,
  "candidates_after_dedupe": 287,
  "suppressed_by_cooldown": 41,
  "authenticated": true
}
```

### 8.3 Markdown 報告格式

```markdown
# GitHub 專案雷達 — 2026-12-23
（partial 時首行警告，見 §5.4）

## 推薦（3）
### 1. owner/repo — 86 分 🆕
- 連結 / 語言 / stars（增速 x/day）/ 授權 / 最近 push
- 為什麼推薦：理由條列（reasons）
- 評分明細：技術棧 27/30 · 活躍 17/20 · 增速 16/20 · 授權 10/10 · 文件 8/10 · 風險 −0

## 觀察（5）
（同格式，較精簡：每筆 3 行內）

## 本次覆蓋範圍
- 查詢：執行 10/12，未掃 2 條（預算用完）：列出查詢與原因
- API 用量：search 10、core 23、快取命中 4、304 驗證 6；剩餘配額 search 18 / core 4920
- 候選：掃到 312、去重後 287、冷卻抑制 41、不推薦 N
- 使用權重：tech_stack 30 / activity 20 / star_velocity 20 / license 10 / docs 10
```

### 8.4 JSON 報告

RunReport 的完整序列化（含 coverage、breakdown、reasons、weights_used），
schema 版本欄位 schema_version: 1。JSON 是給其他工具接的介面：
欄位只增不改名；破壞性變更須升 schema_version 並在 README 註明。

### 8.5 CLI 行為

| 指令 | 行為 | exit code |
|---|---|---|
| radar init | 產生 radar.yaml 範本；已存在則不覆寫、報錯提示 | 0 / 1 |
| radar run | 掃描→評分→去重→寫 reports/YYYY-MM-DD.{md,json}、更新 seen；同日重跑覆寫報告（快取使配額近零） | 0 成功 / 2 限流停損 partial / 1 其他錯誤 |
| radar run --dry-run | 只印查詢清單、優先序、預估請求數；不發請求、不寫檔 | 0 |
| radar run --offline | 只用快取（過期也用、標示 stale）；快取缺的查詢列入未掃；零請求 | 0 |
| radar seen list | 表格印出 seen（repo、first/last seen、last reported、score、stars） | 0 |
| radar seen prune --older-than 180d | 清舊紀錄，印筆數 | 0 |

## 9. 排程範例要求（examples/）

- cron.txt：每日一跑的 crontab 範例，含 log 導向與 exit code 2 的處理說明
  （partial 不是失敗，不要讓 cron 寄錯誤信洗版）。
- github-actions-daily.yml：schedule + workflow_dispatch；
  必須處理 state 跨 run 保存（commit state/ 回 repo，或 actions/cache），
  並在註解說明兩者取捨（commit 會讓 repo 多每日 commit；cache 有淘汰風險，
  冷卻期可能失效）。預設範例用 commit state、報告上傳 artifact。
- 範例中 token 一律用 secrets / 環境變數佔位，不出現任何真實值。

## 10. 錯誤處理總表

| 情況 | 行為 | exit |
|---|---|---|
| 設定檔不存在/格式錯 | 印出欄位路徑與期望型別，不發任何請求 | 1 |
| 無 GITHUB_TOKEN | 警告＋預算下修＋報告標示未認證，繼續 | 0/2 |
| 429 / secondary limit | 立即停損、partial 報告（§5.4） | 2 |
| 預算用完 | 停該類掃描、未掃查詢入報告，正常產報告 | 0 |
| 單查詢 422/5xx/timeout | 記錄跳過，繼續其他查詢 | 0 |
| state/reports 目錄不可寫 | 明確報錯（路徑＋原因），不產半成品報告 | 1 |
| seen.db 損壞 | 報錯並提示備份/刪除重建；不自動刪 | 1 |

原則：能產 partial 報告就產，但 partial 必須明標；絕不默默產出一份看似完整其實缺掃的報告。

## 11. 測試要求

- 全部離線：httpx.MockTransport 注入假回應；CI 不需要 token、不打 GitHub。
- 必測案例：
    1. 評分：各子項邊界（語言命中/未命中、topics 0/1/3+、pushed 天數分段、
    2. 增速公式、授權對照表、風險扣分逐條、clamp 上下限、權重調整後比例正確）。
    3. 查詢：產生條數、去重、正規化、優先序、topic 查詢過長拆批、日期窗計算。
    4. 預算：search 達上限即停且未掃清單正確；未認證下修；remaining ≤2 主動停。
    5. 429 停損：第 k 個請求回 429 → 之後零請求、partial 報告產出、exit code 2。
    6. 快取：新鮮命中零請求；過期 304 用舊 body；過期 200 覆寫；錯誤不入快取。
    7. 去重/冷卻：同輪合併、冷卻抑制、分數 delta 重報、star 倍數重報、prune。
    8. 報告：Markdown golden file（含 partial 版）；JSON schema 欄位齊全。
    9. 設定：預設值、未知欄位警告、型別/範圍錯誤訊息含欄位路徑。
- 覆蓋率目標：scorer.py、queries.py、seen.py ≥ 90%；整體 ≥ 80%。
- API 回應用手寫的最小資料（tests/conftest.py），不錄製真實帳號資料。

## 12. 驗收標準（v1.0）

- [x] pip install . 後 radar init && radar run（有 token）在乾淨目錄可跑完，
  產出當日 md+json 報告，格式符合 §8.3/§8.4。
- [x] 同日第二次 radar run：search 請求數為 0（全快取命中）或僅 304 驗證。
- [x] 模擬 429（mock 或手動把預算設 0 以外的方式）：partial 報告、exit 2、無重試請求。
- [x] 把 max_search_requests_per_run 設為 2：報告覆蓋範圍正確列出未掃查詢與原因。
- [x] 冷卻：同一 repo 連續兩天高分，第二天不重複出現在推薦（除非觸發重報條件且有標示）。
- [x] 改權重（如 tech_stack: 50）後分數與報告「使用權重」同步反映。
- [x] --dry-run 零請求零寫檔；--offline 零請求可重產報告。
- [x] 測試全綠且離線可跑；ruff 無錯誤。
- [x] repo 內無任何 token/個人資料；.gitignore 涵蓋 state/、reports/、.env、radar.yaml。
- [x] README 快速開始與實際 CLI 一致；examples 兩份範例可照貼使用（改路徑/token 佔位即可）。

## 13. 分階段里程碑

### M1 — MVP（v0.1）：先能每天跑

config 載入、查詢產生（A+B 類）、循序 client（預算＋429 停損，先不做快取）、
評分（§6 全表，docs 先不含 README 子項）、seen 去重＋冷卻、md/json 報告含覆蓋範圍。
驗收：§12 前四項（快取項除外）＋評分/冷卻/429 單元測試。

### M2 — 快取與預算完整化（v0.2）

ETag 快取、查詢去重、remaining 主動停、未認證下修、--dry-run、--offline。
驗收：同日重跑 search 零請求；離線重產報告與原報告一致（除 generated_at）。

### M3 — Enrichment 與歷史增速（v0.3）

入圍者 README 補查、docs 完整評分、seen star 快照增速、re_report 條件完整實作、
seen list/prune。
驗收：docs_partial 標示正確；重報理由含數字。

### M4 — v1.0 發布

examples 驗證（cron＋Actions 實跑一輪）、README/文件對齊、JSON schema 凍結 v1、
覆蓋率達標、打 tag v1.0.0。
驗收：§12 全部。

每階段完成定義：程式＋測試＋文件同步更新；不留「之後再補測試」的階段。

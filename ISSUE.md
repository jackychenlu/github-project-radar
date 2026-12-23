# 實作進度：github-project-radar v1.0

依 [SPEC.md](https://github.com/jackychenlu/github-project-radar/blob/main/SPEC.md) 的里程碑實作。

- [x] M1 — 設定、查詢、循序 client（預算＋限流停損）、評分、冷卻、Markdown／JSON 報告
- [x] M2 — 快取、查詢去重、剩餘配額不足時主動停、未認證下修、`--dry-run`、`--offline`
- [x] M3 — README 補查、和上次掃描比的 star 增速、重報條件、`seen list`／`prune`
- [ ] M4 — 排程範例實跑、文件對齊、覆蓋率、`v1.0.0`

實作時查證後修正的規格（SPEC 已更新）：

- GitHub 搜尋的 OR 不能用在 topic 上，改成一個 topic 一條查詢
- 搜尋回應沒有 ETag，304 驗證只用在 README
- 重報條件改和「上次報告時」比，不和昨天比，否則慢慢成長的專案永遠不會重報
- 同一天重跑用當天第一次執行前的紀錄判斷，否則第二次的報告會是空的

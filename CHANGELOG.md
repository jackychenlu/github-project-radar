# Changelog

## 未發布

- 權重總和和推薦門檻對不上時，執行時會警告
- 報告只替 `https://github.com/` 的網址產生連結
- 新增參與開發與安全性回報的說明；移除 `ISSUE.md`，進度改看 GitHub issue
- 改寫 README：加上真實報告的畫面、流程圖、環境需求與常見問題
- 新增英文版 README（`README.en.md`），兩個版本互相連結

## 1.0.0

第一版。

- 依語言與 topic 搜尋新專案、依語言搜尋活躍專案
- 可調權重、附理由的評分
- 冷卻期與重報條件
- 請求預算、快取、碰到限流立即停止
- Markdown 與 JSON 報告（`schema_version: 1`）
- cron 與 GitHub Actions 範例

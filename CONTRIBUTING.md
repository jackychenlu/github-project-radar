# 參與開發

需要 Python 3.11 以上和 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest --cov=radar
```

測試全部離線，不需要 token。

不能放寬的原則：循序送出請求、遵守搜尋預算、碰到 429 立刻停止不重試、報告要寫出漏掉的範圍。

## 送 PR

- 先開 issue 談一下比較大的改動，免得白做。
- 一個 PR 做一件事，行為有變就要有測試。
- 和 [SPEC.md](SPEC.md) 不同時，兩邊一起改。
- 使用者看得到的改動，在 [CHANGELOG.md](CHANGELOG.md) 的「未發布」加一行。
- 說明文件用繁體中文，程式碼註解用英文。

## 更新相依套件

開發工具的版本鎖在 `uv.lock`，GitHub Actions 鎖在 commit SHA。Dependabot 每週檢查一次，發布未滿 7 天的版本會先等等。

安全性問題請看 [SECURITY.md](SECURITY.md)。

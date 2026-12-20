# 每日設計靈感誌（Design Daily）

這是一套**全自動、免費託管**的靜態網站專案：每天下午 **17:00（台灣時間）** 由 GitHub Actions 自動執行，從 8 大設計領域的 RSS 來源抓取**不重複的真實作品圖片**（每則優先抓 2 張，只抓到 1 張就自動切為大圖版型，絕不塞假圖或色票卡），並可選擇搭配 Gemini API 自動生成繁體中文視覺賞析，最後自動部署到 GitHub Pages。

## 專案結構

- `config/sources.json`：8 大領域 RSS 來源與排除關鍵字（`平面設計` 已設定排除新聞、評論、年度盤點與研究）。
- `scripts/fetch_and_build.py`：抓取 RSS、從原始網頁提取 `og:image` 與正文大圖並嚴格去重、產出每日 JSON 與歷史存檔。
- `site/index.html`：乾淨的單頁雜誌前端（8 大分類切換、真實雙圖/單圖排版、點擊放大 Lightbox、歷史期數切換、跨日收藏）。
- `.github/workflows/daily-update.yml`：每天 UTC `09:00`（台灣 `17:00`）自動執行並部署。

## 5 分鐘上線步驟

1. **建立 GitHub Repository**
   - 登入 GitHub 建立一個新倉庫（例如 `design-daily`），把這個壓縮檔解壓後的所有檔案（包含 `.github/` 隱藏資料夾）上傳進去。

2. **開啟 GitHub Pages**
   - 到倉庫的 `Settings` → `Pages` → `Source` 選擇 **GitHub Actions**。

3. **開啟 Actions 寫入權限**
   - 到 `Settings` → `Actions` → `General` → `Workflow permissions`，勾選 **Read and write permissions** 並按 Save。

4. **（選用但推薦）設定 Gemini API Key**
   - 到 [Google AI Studio](https://aistudio.google.com/) 申請一組免費額度的 API Key。
   - 回到 GitHub 倉庫：`Settings` → `Secrets and variables` → `Actions` → `New repository secret`。
   - Name 填 `GEMINI_API_KEY`，Value 貼上你的金鑰。
   - 沒填也能跑，只是文字說明會直接顯示清理後的原文摘要。

5. **手動跑第一次測試**
   - 到倉庫的 `Actions` 分頁 → 點選左側「每日更新設計靈感誌」→ 按右邊 **Run workflow**。
   - 跑完約 1–2 分鐘後，就能從 `Settings` → `Pages` 看到你的專屬固定網址，之後每天下午 17:00 左右會自動更新。

## 常見調整

- **新增或替換來源**：直接編輯 `config/sources.json` 裡的 `feeds` 陣列即可。
- **修改每日數量**：修改每個分類底下的 `limit`（預設 `5`）。
- **部分網站抓不到圖或破圖怎麼辦**：`scripts/fetch_and_build.py` 會跳過沒有抓到真實圖片的文章；前端 `<img>` 已加上 `referrerpolicy="no-referrer"` 來避開大部分防盜連設定。

# Weibo 超話自動簽到（PyQt + Playwright）

一個有 GUI 的微博超話簽到工具：先透過內建瀏覽器掃碼登入，再批量打開超話頁面完成簽到。

## 特色

* ✅ 內建登入頁：用微博 App 掃碼登入（Qt WebEngine）
* ✅ 一鍵「全部簽到」：背景執行、不凍結 UI（QThread）
* ✅ 容錯與偵測：已簽到/可簽/未知狀態判斷 + 重試 + 退流
* ✅ 詳細 Log：同時輸出到檔案，便於除錯

---

## 環境需求

* Python 3.11（建議）
* 作業系統：Windows / macOS / Linux（需能執行 Qt WebEngine）
* 套件依賴：見 `requirements.txt`（會自動安裝）
* 第一次執行需下載 Playwright 的 Chromium

---

## 安裝與執行

### 1) 下載與安裝

```bash
# 取得原始碼
git clone <your-repo-url>
cd <your-repo-folder>

# 建議使用虛擬環境
python -m venv .venv
# Windows
.\.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate

# 安裝依賴
pip install --upgrade pip
pip install -r requirements.txt

# 安裝 Playwright 瀏覽器（第一次一定要）
playwright install chromium
```

### 2) 執行

```bash
python app.py
```

* 進入「登入頁」後，請用微博 App 掃碼並在手機上確認登入。
* 成功後會進入主頁清單，按「全部簽到」。

> 啟動時會清理本地 cookies / QtWebEngine cache，避免殘留狀態。

---

## 使用說明

1. **刷新超話列表**：按「刷新超話列表」讀取你已關注的超話（支援翻頁，非只取前 20 筆）。
2. **全部簽到**：按「全部簽到」後由 QThread 背景逐一處理，每個超話的結果都會即時更新到列表。
3. **狀態判斷與容錯**：

   * **已簽到**：偵測到已簽狀態則不點擊。
   * **可簽到**：找到按鈕後點擊，等待並二次確認。
   * **未知**：自動滾動一次，必要時退避重試（指數退避）。
   * 若偵測到 **登入過期** 會回報提示。
4. **退流與重試**：每個超話間隨機等待 2–5 秒；遇到例外按 3、6… 秒退避重試。

---

## 資料與 Log 位置

* Cookies：`./.data/cookies.json`（啟動時會清理舊檔以確保重新登入）。
* Log：`./.data/logs/`

  * `app.log`：應用事件（循環檔）。
  * `weibo_client.log`：簽到細節，已設定即時 flush，不會漏段。

---

## 常見問題（FAQ）

### Q1. 為什麼 GUI 以前會卡住？

傳統作法會在主執行緒跑長任務，導致 UI event loop 被阻塞。此專案以 **QThread 背景執行簽到**，並透過 Signal 回傳進度，主執行緒只做畫面更新，不會卡死。

### Q2. 為什麼有時候只看到 20 個超話？

微博後端 API 為分頁回傳。本專案在拉取超話時會自動以 `page=1,2,...` 逐頁抓取直到沒有更多資料為止。

### Q3. 已簽到是否會被判定成功？

是。若頁面狀態顯示「已簽到」，就直接當作成功且不會點擊；可簽到時才會按鈕點擊並二次確認。

### Q4. 需要代理（proxy）嗎？

視你的網路環境而定。若需要，可在建立 Playwright context 時加入 proxy 設定（原始碼預設未開）。

---

## （可選）打包成桌面 App（PyInstaller）

> 建議 **one-folder** 模式，並將 **Chromium** 放在專案的 `ms-playwright/`；執行時透過環境變數 `PLAYWRIGHT_BROWSERS_PATH` 指到該資料夾，避免使用者再次下載。

### 1) 一次性準備（下載瀏覽器到專案內）

**Windows（PowerShell/CMD）**

```bat
python -m venv .venv
.\.venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt pyinstaller

set PLAYWRIGHT_BROWSERS_PATH=ms-playwright
playwright install chromium
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt pyinstaller

export PLAYWRIGHT_BROWSERS_PATH=ms-playwright
playwright install chromium
```

> 可選：在 `app.py` 開頭加入：
>
> ```python
> import os, sys
> from pathlib import Path
> def _resource_path(rel: str) -> str:
>     base = getattr(sys, "_MEIPASS", ".")
>     return str(Path(base) / rel)
> os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", _resource_path("ms-playwright"))
> ```
>
> 讓打包後執行檔自動使用同層的 `ms-playwright/`。

### 2) 打包指令（one-folder）

**Windows**

```bat
pyinstaller --name WeiboSign --noconsole --clean ^
  --collect-all playwright --hidden-import playwright.sync_api ^
  --add-data "ms-playwright;ms-playwright" --add-data ".data;./.data" ^
  app.py
```

**macOS / Linux**

```bash
pyinstaller --name WeiboSign --noconsole --clean \
  --collect-all playwright --hidden-import playwright.sync_api \
  --add-data "ms-playwright:ms-playwright" --add-data ".data:.data" \
  app.py
```

> 產物位於 `dist/WeiboSign/`：可執行檔 + `ms-playwright/` + `.data/`。
> 如需圖示可加 `--icon icon.ico`（Windows）或 `--icon icon.icns`（macOS）。

---

## 專案結構（建議）

```
app.py          # 入口：清 cookies、登入頁、切主頁（Qt 堆疊）
gui_login.py    # 登入頁：SSO 掃碼、攔截 SUB、驗證 /api/config
gui_main.py     # 主頁：刷新超話清單；QThread 背景簽到與即時更新
weibo_client.py # Playwright + requests：取清單(含翻頁)、簽到、退流/重試
storage.py      # 本地 cookies 存取於 ./.data/cookies.json
requirements.txt# 依賴列表（PyQt5、PyQtWebEngine、requests、playwright）
```

---

## 版權與免責

僅供學習研究，請遵守微博平台使用條款並自行承擔使用風險。

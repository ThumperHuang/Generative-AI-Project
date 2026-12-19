# 修稿小助手（xiugao-helper）

## 專案簡介

修稿小助手是一個以 YAML 設定檔驅動的「擬稿 → 審稿 → 判斷 → 退回修改」通用文字生成迴圈引擎。本階段實作個人化文書（`essay`）任務：先檢查素材是否足夠具體，再規劃四段大綱與撰寫初稿，接著透過程式化的硬規則檢查與獨立 AI 審稿評估品質，未達標時退回修改（最多修改 `max_rounds` 次），並記錄每一輪的分數、缺點與修改歷程。

專案同時提供單次直接生成的對照組（`baseline.py`）與實驗結果彙整工具（`summarize.py`），方便量化比較多輪修稿迴圈與單次生成的效果差異。

程式連結：[GitHub 公開專案](https://github.com/ThumperHuang/Generative-AI-Project)；網頁連結：[GitHub Pages 動態版](https://thumperhuang.github.io/Generative-AI-Project/)。

### 專案簡報

- [可翻頁 HTML 簡報](slides/index.html)：支援方向鍵、上一頁／下一頁與 PDF 匯出。
- [1920×1080 PDF 簡報](slides/project-deck.pdf)：包含專案目標、模型、流程、實作連結、操作截圖、實驗結果與反思。

### 專案目的與目標使用者

本專案希望協助需要撰寫個人化文書的學生或申請者，把零散的經歷素材整理成具體、真誠且符合字數與段落要求的文章。主要目標不是一次生成完美文章，而是讓「素材檢查、規劃、擬稿、審稿、修改」變成可觀察、可重複的流程，並透過硬規則與對照組評估多輪修稿是否確實優於單次直寫。

### 使用的模型

目前 `configs/essay.yaml` 使用 Groq API 的兩個模型：

- `qwen/qwen3.8-27b`：負責規劃、擬稿與修改，溫度設為 `0.7`。
- `openai/gpt-oss-120b`：負責素材檢查與獨立審稿，溫度設為 `0.2`。

擬稿與審稿使用不同模型，目的是降低同一模型自評偏高的問題；模型名稱需與 Groq 後台可用版本一致。

---

## 安裝方式

1. 確認環境為 Python 3.10 以上（Windows / PowerShell）。
2. 建立並啟用虛擬環境後，安裝 `requirements.txt` 列出的相依套件：

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

---

## 設定 API 金鑰

本專案僅透過環境變數 `GROQ_API_KEY` 讀取 Groq API 金鑰，不會將金鑰寫入程式碼、設定檔或紀錄檔中。

執行真實 API 前，請先在 PowerShell 設定環境變數：

```powershell
$env:GROQ_API_KEY = "請填入你的Groq金鑰"
```

並確認 `configs/essay.yaml` 中的 `draft_model` 與 `review_model` 已填入 Groq 後台對應的模型名稱。

---

## 執行指令

### 1. 執行修稿迴圈引擎（`engine.py`）

真實 API 模式：

```powershell
.venv\Scripts\python.exe engine.py --config configs/essay.yaml --input inputs/sample1.txt
```

Mock 模式（不呼叫外部 API）：

```powershell
.venv\Scripts\python.exe engine.py --config configs/essay.yaml --input inputs/sample1.txt --mock
```

### 2. 執行對照組單次直寫（`baseline.py`）

真實 API 模式：

```powershell
.venv\Scripts\python.exe baseline.py --config configs/essay.yaml --input inputs/sample1.txt
```

Mock 模式（不呼叫外部 API）：

```powershell
.venv\Scripts\python.exe baseline.py --config configs/essay.yaml --input inputs/sample1.txt --mock
```

### 3. 彙整實驗結果（`summarize.py`）

讀取 `logs/` 內的 `essay_*.json` 與 `baseline_*.json`（預設僅統計 `mock: false` 的真實紀錄，並排除模擬與未標記舊紀錄），在終端機印出簡表並輸出 `outputs/summary.md`：

```powershell
.venv\Scripts\python.exe summarize.py
```

若需要一併納入模擬紀錄或未標記舊紀錄，可加上選用參數：

```powershell
.venv\Scripts\python.exe summarize.py --include-mock --include-unknown
```

### 4. 執行單元測試（`unittest`）

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 設計說明

### 1. 擬稿與修改迴圈
引擎依序執行「素材檢查 → 規劃大綱 → 撰寫初稿（第 0 輪）→ 硬規則檢查與 AI 審稿 → 判斷 → 退回修改」。每次退回修改都會附上硬規則問題、審稿缺點與修改建議；達到門檻即提前結束，最多修改 `max_rounds`（預設 3）次（即最多評審 4 輪）。

### 2. 獨立審稿機制
審稿呼叫為完全獨立的 LLM 請求，傳入「大綱、原始素材與當輪稿件」以核對事實與檢查疑似編造，但不帶入擬稿或先前修改的對話歷史，並可使用與擬稿不同的 `review_model`（搭配較低的 `temperature = 0.2`），同時要求先列出至少 3 個引用原文的缺點再給分，以降低自我美化與自評偏高的問題。

### 3. 硬規則把關
透過確定性的程式檢查避免純靠 AI 打分放水，目前 `configs/essay.yaml` 的硬規則為：
- **字數 400 到 1000**（去除所有空白字元後計算）
- **段落數至少 4 段**（以空行分段）
- **必要關鍵字**（可依需求於 `required_keywords` 設定）

必須「平均分數 >= `pass_threshold`（4.0）」且「硬規則全數通過」才算通過。

### 4. 為何需要對照組（`baseline.py`）
為了驗證多輪修稿迴圈是否真的優於單次提示詞直接生成，`baseline.py` 使用同一份素材與 `draft_model` 只呼叫一次直接寫完文章（不規劃、不修改），再以完全相同的硬規則與獨立 `review` 提示詞進行公平評分，讓實驗數據可進行同基準比較。

---

## 已知限制

- **審稿模型可能偏高**：即使採用獨立審稿與先列缺點再給分，部分 LLM 仍可能給出較寬鬆的分數。
- **結果具有隨機性**：受限於 LLM 生成特性（特別是擬稿 `temperature = 0.7`），相同素材多次執行的初稿品質、修改輪數與最終分數可能有所波動。
- **字數控制不穩**：語言模型對中文字數的精確計數能力有限，仍可能出現超出或低於目標字數的情況，需仰賴硬規則檢查與退回刪減機制修正。

## 網頁介面

### 啟動方式

在 Windows PowerShell 中，安裝相依套件並啟動本機伺服器。使用真實模式前，請在目前終端機設定 `GROQ_API_KEY`；此範例中的金鑰文字只是佔位符：

```powershell
pip install -r requirements.txt
$env:GROQ_API_KEY = "你的金鑰"
python server.py
```

使用 Mock 模式不需要設定 API 金鑰。啟動後，在瀏覽器開啟 <http://127.0.0.1:8000>；回到 PowerShell 按 `Ctrl+C` 可停止伺服器。

### GitHub Pages 動態版

GitHub Pages 版位於 <https://thumperhuang.github.io/Generative-AI-Project/>；前端由 GitHub Pages 提供，後端則部署在 Render。頁面可自行勾選 Mock 模式：

- 勾選 Mock：使用固定模擬內容，不呼叫 AI。
- 取消勾選：呼叫 Render 後端的真實模式；後端需在 Render 環境變數設定 `GROQ_API_KEY`。

Render Blueprint 設定在 `render.yaml`，後端已部署於 <https://generative-ai-project-api.onrender.com>。若需重新建立服務，可由 [Deploy to Render](https://render.com/deploy?repo=https://github.com/ThumperHuang/Generative-AI-Project) 進行；請在 Render Dashboard 的 Environment 中設定 `GROQ_API_KEY`。免費方案首次喚醒可能需要等待。

### 操作流程

1. 從下拉選單選擇設定檔，貼上素材並按「開始修稿」。
2. 執行期間畫面每秒查詢一次進度；真實模式通常需要一到兩分鐘，超過 20 秒時頁面會顯示稍候提示。
3. 完成後可查看通過與否、最終稿、每輪分數、缺點與建議，並使用「複製」按鈕複製最終稿。

### Mock 模式

Mock 模式只用來測試流程與介面，不會呼叫 AI。它使用固定的模擬內容，不會依貼上的素材產生稿件，因此不能用來評估內容品質或是否忠於素材。

### 安全限制與使用限制

- 本機 `python server.py` 只綁定 `127.0.0.1`，僅本機可連線；Render 部署由平台以 `0.0.0.0` 提供外部服務。
- 金鑰只由伺服器從環境變數 `GROQ_API_KEY` 讀取；網頁不提供金鑰輸入欄位，也不會將金鑰寫入檔案。
- 網頁模式呼叫引擎時不儲存結果，因此不會寫入 `outputs/` 與 `logs/`。
- 同一時間只允許一個修稿工作；已有工作執行時，新請求會收到 HTTP 429。
- 回傳給網頁的錯誤訊息使用固定中文提示，不包含堆疊內容或金鑰。
- 前端使用 `textContent` 顯示後端文字。
- 素材去除前後空白後最多 5000 字。
- 工作紀錄只存在伺服器記憶體，最多保留最近 20 筆；伺服器重啟後紀錄會消失。
- 同時只允許一個修稿工作，工作紀錄也只存在單一服務程序的記憶體；目前不適合高並發或長期公開服務。

### API 簡表

| 方法與路徑 | 用途 | 主要回應碼 |
| --- | --- | --- |
| `GET /api/configs` | 列出可選的 YAML 設定檔檔名 | `200` |
| `POST /api/run` | 提交修稿工作並取得 `job_id` | `200` 已建立工作；`400` 輸入、設定或金鑰錯誤；`429` 工作忙碌；`500` 伺服器無法載入設定或啟動工作 |
| `GET /api/jobs/{job_id}` | 查詢工作狀態、進度事件與完成結果 | `200`；`404` 工作不存在或已不在保留紀錄中 |
| `GET /favicon.ico` | 瀏覽器網站圖示請求 | `204` |

### 測試

在專案根目錄執行完整測試：

```powershell
python -m unittest discover -s tests -v
```

本次執行結果為 **42 項測試通過**。

---

## 專案展示與反思

### 調整與引導過程

- 最初以單次直寫作為基準，後續加入「素材檢查 → 大綱 → 初稿 → 獨立審稿 → 退回修改」迴圈，並以對照組驗證效果。
- 為避免審稿模型只依自身稿件打分，審稿時同時傳入大綱、原始素材與當輪稿件，並要求先列出引用原文的缺點再給分。
- 為避免只靠 AI 分數放水，加入字數、段落數與必要關鍵字等程式化硬規則；只有平均分數達標且硬規則全過才算通過。
- 本機網頁版採用背景工作與輪詢，避免同步請求長時間占住 HTTP 連線；工作紀錄則限制為最近 20 筆。
- GitHub Pages 只能提供靜態前端，因此 Pages 版透過 CORS 連線到 Render FastAPI 後端；真實模式的金鑰只存在 Render 環境變數。

### 最終成果

- 本機 `server.py` 提供設定檔清單、背景執行、進度輪詢與錯誤處理；前端可顯示每輪分數、缺點、建議與最終稿。
- GitHub Pages 動態版可直接開啟：<https://thumperhuang.github.io/Generative-AI-Project/>，並可切換 Mock/真實模式；已驗證 Render 後端可回傳設定檔、建立 job、輪詢完成，且 Pages 可透過 CORS 呼叫後端。
- 專案完整測試為 **42 項通過**；真實 API 實驗共 10 筆，迴圈組 5 筆全部通過，對照組 5 筆全部未通過。

### 文字與操作畫面

可先開啟 [GitHub Pages 動態版](https://thumperhuang.github.io/Generative-AI-Project/)查看介面；勾選 Mock 可測試固定流程，取消勾選可使用 Render 真實模式。操作時可截取「貼上素材、開始修稿、即時進度、每輪分數表、最終稿與複製」畫面。

![GitHub Pages 動態版操作畫面](https://image.thum.io/get/width/1200/crop/800/noanimate/https://thumperhuang.github.io/Generative-AI-Project/)

### 反思與限制

- 真實模式仍受模型輸出與字數控制能力影響，可能出現細節弱化或分數波動。
- Pages 版只能提供前端；Python 與 Groq 呼叫由 Render 後端執行，後端金鑰不會傳到瀏覽器。
- 本機網頁版只適合單人使用，工作紀錄存在記憶體，伺服器重啟後會消失。
- 未來可增加可切換的模型設定、更多輸入情境測試，以及更完整的操作截圖。

---

## 實驗結果

以下為真實 API 實驗（`mock: false`，共 10 筆：迴圈組 5 筆、對照組 5 筆）依 `outputs/summary.md` 彙整的結果（詳見 `outputs/analysis.md`）：

### 每次實驗明細

| 類型 | 來源 | 時間 | 輪數 | 最終平均分數 | 具體性 | 真誠度 | 結構 | 語氣格式 | 硬規則問題數 | 字數 | 是否通過 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 迴圈 | 真實 | 20261213_212844 | 1 | 4.50 | 4 | 4 | 5 | 5 | 0 | 864 | 通過 |
| 對照 | 真實 | 20261213_212916 | 1 | 3.75 | 4 | 3 | 4 | 4 | 1 | 1130 | 未通過 |
| 迴圈 | 真實 | 20261213_213039 | 1 | 4.00 | 4 | 4 | 4 | 4 | 0 | 781 | 通過 |
| 對照 | 真實 | 20261213_213104 | 1 | 4.00 | 4 | 3 | 5 | 4 | 1 | 1049 | 未通過 |
| 迴圈 | 真實 | 20261213_213313 | 3 | 4.75 | 5 | 4 | 5 | 5 | 0 | 652 | 通過 |
| 對照 | 真實 | 20261213_213345 | 1 | 3.50 | 3 | 3 | 4 | 4 | 1 | 1109 | 未通過 |
| 迴圈 | 真實 | 20261213_213503 | 1 | 4.00 | 4 | 4 | 4 | 4 | 0 | 752 | 通過 |
| 對照 | 真實 | 20261213_213533 | 1 | 4.00 | 3 | 4 | 5 | 4 | 1 | 1141 | 未通過 |
| 迴圈 | 真實 | 20261213_213620 | 1 | 4.00 | 4 | 4 | 4 | 4 | 0 | 753 | 通過 |
| 對照 | 真實 | 20261213_213708 | 1 | 3.75 | 3 | 4 | 4 | 4 | 1 | 1048 | 未通過 |

### 分組平均比較（迴圈組 vs 對照組）

| 分組 | 實驗次數 | 通過次數 | 通過率 | 平均輪數 | 平均最終分數 | 具體性 | 真誠度 | 結構 | 語氣格式 | 平均硬規則問題數 | 平均字數 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 迴圈組 | 5 | 5 | 100.0% | 1.40 | 4.25 | 4.20 | 4.00 | 4.40 | 4.40 | 0.00 | 760.4 |
| 對照組 | 5 | 0 | 0.0% | 1.00 | 3.80 | 3.40 | 3.40 | 4.40 | 4.00 | 1.00 | 1095.4 |

### 觀察與小結

- 迴圈組通過率 100.0%（5 筆皆通過，其中 4 筆於第 0 輪直接通過、1 筆經 2 次修改後於第 2 輪以 4.75 分通過），平均最終分數 4.25、平均字數 760.4 字。
- 對照組通過率 0.0%（5 筆全部超出 1000 字上限，平均字數 1095.4 字），平均最終分數 3.80，且在具體性（3.40 vs 4.20）與真誠度（3.40 vs 4.00）均低於迴圈組。
- 人工抽查顯示迴圈組最終稿未見事實編造（0/5），但因字數精簡偶有細節或成果弱化（4/5）；對照組雖保留較多細節，但較常出現情緒推測／名稱誤寫／佔位符（3/5）、簡體字（3/5）與詞彙擴寫。

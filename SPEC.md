# 修稿小助手(xiugao-helper)規格書 v2

## 1. 目標
做一個通用的「擬稿 → 審稿 → 判斷 → 退回修改」迴圈引擎。
引擎固定,只換 YAML 設定檔就能處理不同任務。
本階段只做 MVP:個人化文書(essay)。

## 2. 技術限制(務必遵守)
- 語言:Python 3.10 以上(使用者環境為 Python 3.14、Windows、PowerShell)
- 只能使用:標準函式庫、pyyaml、groq(Groq 官方 SDK)
- 禁止使用 LangChain、LlamaIndex 等框架
- API 金鑰只能從環境變數 GROQ_API_KEY 讀取,不可寫進程式碼、設定檔或紀錄
- 不可讀取、輸出或要求使用者提供金鑰內容
- 程式要簡單易讀,每個函式都有簡短註解(繁體中文)
- LLM 呼叫集中在 call_llm() 一個函式,方便日後換成其他供應商
- call_llm 的 temperature 為參數:擬稿與修改用 0.7,審稿與素材檢查用 0.2
- 引擎不可寫死任務內容。提示詞、rubric、門檻、最大輪數、硬規則、模型名稱都從 YAML 讀
- 使用者已自行建立 .venv 並安裝套件,不要重新建立或安裝
- 執行 Python 時使用專案內 .venv\Scripts\python.exe

## 3. Windows 與路徑規範
- 專案路徑含中文與空格,所有路徑用 pathlib.Path 處理
- 所有檔案讀寫一律指定 encoding="utf-8"
- 寫 JSON 時使用 ensure_ascii=False
- 終端機輸出中文時,程式開頭呼叫 sys.stdout.reconfigure(encoding="utf-8")

## 4. 資料夾結構
專案根目錄即為目前資料夾(Final Project),不要再多包一層。
```
Final Project\
├── engine.py          通用迴圈引擎
├── baseline.py        對照組(任務 3 才做)
├── summarize.py       實驗結果整理(任務 3 才做)
├── configs\essay.yaml
├── inputs\            使用者素材(.txt)
├── outputs\           最終成品
├── logs\              每輪分數與修改紀錄(JSON)
├── tests\             單元測試
├── SPEC.md
├── README.md          (任務 3 才做)
├── requirements.txt   只含 pyyaml 與 groq
└── .gitignore
```

## 5. 流程
1. 素材檢查(AI):判斷素材是否具體(有真實事件、時間、行動、結果)。
   不足就輸出 2 到 3 個追問並結束,不進入後續步驟。
2. 規劃(AI):產生大綱(開場、經歷、動機、結尾)。
3. 擬稿(AI):依大綱與素材寫初稿,此為第 0 輪。
4. 硬規則檢查(程式):字數範圍、段落數、必要關鍵字。
5. 軟規則審稿(AI):
   - 必須是獨立的 LLM 呼叫,只傳入「大綱與當輪稿件」,不帶入擬稿的對話歷史
   - 要求「先列至少 3 個缺點並引用原文,再打分」
   - 輸出 JSON:weaknesses、scores、suggestions
6. 判斷(程式):平均分數 >= pass_threshold(4.0)且硬規則全過,才通過。
   否則把「硬規則問題 + 缺點 + 建議」附上,退回擬稿修改。
   最多修改 max_rounds(3)次,即最多評審 4 次(第 0 輪到第 3 輪)。
   不可有其他迴圈。
7. 輸出(程式):
   - outputs\{task}_{時間}.md:最終稿
   - logs\{task}_{時間}.json:每輪的分數、平均、缺點、建議、硬規則問題、該輪稿件
   - 若最終未通過,紀錄中要標示 passed=false 與原因

## 6. Rubric(每項 1 到 5 分,整數)
- specificity 具體性:有沒有真實事件與細節
- sincerity 真誠度:有沒有空泛套話
- structure 結構:是否符合大綱
- tone 語氣與格式:是否符合場合與字數

## 7. 硬規則(essay.yaml)
- 字數 400 到 800(去除所有空白字元後計算)
- 段落數至少 4(以空行分段)
- required_keywords 可為空

## 8. 設定檔(essay.yaml)必要欄位
- task_name
- draft_model、review_model(可設為不同模型,以減少自評偏高)
- pass_threshold、max_rounds
- prompts:check_material、plan、draft、revise、review
- hard_rules:min_chars、max_chars、min_paragraphs、required_keywords
- 所有提示詞需要求「一律使用繁體中文」

## 9. 錯誤處理
- 缺少 GROQ_API_KEY:印出清楚的中文錯誤訊息並結束
- LLM 回傳的 JSON 解析失敗:
  先嘗試擷取第一個 { 到最後一個 },仍失敗則重試,最多 2 次,再失敗才報錯
- 遇到 rate limit(HTTP 429):等待數秒後重試,最多 3 次,並印出提示
- 審稿 JSON 缺少必要欄位或分數不在 1 到 5 之間時,視為格式錯誤並重試

## 10. Mock 模式(任務 2 才做)
- engine.py 提供 --mock 參數,不呼叫 API 也能測試迴圈
- mock 邏輯放在獨立函式,不可混入判斷邏輯
- 模擬分數:第 0 輪 3.0、第 1 輪 3.5、第 2 輪 4.2(通過)

## 11. 測試要求
- 用標準函式庫 unittest,放在 tests\
- 執行方式:python -m unittest discover -s tests -v
- 保護測試:門檻設為 5.0 時,必須在滿 max_rounds 次修改後停止

## 12. 範圍控制
- 每次只做使用者指定的任務,不可擅自提前做後面的任務
- 不新增本文件沒有列出的功能或套件
- 完成後用白話文列出建立或修改的每個檔案及用途

## 13. 之後才做(現在不要做)
- slides.yaml 與 HTML 模板
- 對照組 baseline.py 與 summarize.py(任務 3)
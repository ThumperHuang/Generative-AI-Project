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
├── engine.py          通用迴圈引擎(已完成)
├── baseline.py        對照組:單次直接擬稿與獨立審稿(已完成)
├── summarize.py       實驗結果整理與統計(已完成)
├── configs\essay.yaml
├── inputs\            使用者素材(.txt)
├── outputs\           最終成品與 summary.md
├── logs\              每輪分數與修改紀錄(JSON)
├── tests\             單元測試
├── SPEC.md
├── README.md          專案說明文件(已完成)
├── requirements.txt   只含 pyyaml 與 groq
└── .gitignore
```

## 5. 流程
1. 素材檢查(AI):
   - 充分性判定標準:素材中只要有 2 件以上具體經歷(含時間、人數、數字或明確事件其中之一),且能看出申請對象、目的與想表達的重點,即判定足夠(sufficient=true)。只有在明顯空泛(例如只有形容詞、完全沒有事件)時才判定不足,不可因「還可以更詳細」就退件。
   - 不足時最多輸出 2 個具體追問並結束,不進入後續步驟,且不得重複追問素材已出現的資訊。
   - 輸出 JSON 可含選填欄位 suggestions(字串清單,缺少時視為空清單);足夠時若有 suggestions,僅於終端機印出提示並繼續執行。suggestions 僅在缺少具體經歷時提醒,不得建議加入素材外的量化數據。
2. 規劃(AI):產生四段式大綱(開場、經歷、動機、結尾),每段須標明使用素材中的哪幾件事,不可新增素材沒有的事實或做法。
3. 擬稿(AI):依大綱與素材寫初稿,此為第 0 輪。
   - 禁止編造規則:規劃、擬稿與修改皆不可新增或推測素材沒有的數字、百分比、成績、人數、獎項、日期、活動名稱或事實;素材沒有數據時以定性描述取代,且人數與角色須與素材完全一致。
4. 硬規則檢查(程式):字數範圍、段落數、必要關鍵字。
5. 軟規則審稿(AI):
   - 必須是獨立的 LLM 呼叫,同時傳入「大綱、原始素材與當輪稿件」,用於比對檢查是否有「疑似編造」,仍不帶入擬稿與先前修改的對話歷史。
   - 要求「先列至少 3 個缺點並引用原文,再打分」。若稿件出現素材沒有的數字或事實,須在 weaknesses 指出「疑似編造」並引用原文,且 specificity(具體性)不得高於 3 分。
   - 輸出 JSON:weaknesses、scores、suggestions。
6. 判斷(程式):平均分數 >= pass_threshold(4.0)且硬規則全過,才通過。
   否則把「硬規則問題(含 target_min_chars / target_max_chars 調整提示) + 缺點 + 建議」附上,退回擬稿修改。
   修改時若審稿建議補數據但原始素材沒有,須忽略該建議並在編造禁令下改善其他缺點。
   最多修改 max_rounds(3)次,即最多評審 4 次(第 0 輪到第 3 輪)。不可有其他迴圈。
7. 輸出與統計(程式):
   - outputs\{task}_{時間}.md:最終稿
   - logs\{task}_{時間}.json:頂層含 mock 布林欄位(--mock 為 true,否則為 false),並記錄每輪的分數、平均、缺點、建議、硬規則問題、該輪稿件;若最終未通過,紀錄中標示 passed=false 與原因。
   - baseline.py:使用同一素材、draft_model(單次直寫,不規劃不修改)與獨立 review 審稿(大綱欄位以原始素材代替),輸出 outputs\baseline_{時間}.md 與 logs\baseline_{時間}.json(頂層亦含 mock 布林欄位)。
   - summarize.py:讀取 logs\ 內 essay_*.json 與 baseline_*.json,預設只納入頂層 mock == false 的真實紀錄,排除 mock == true 與無 mock 欄位的未標記舊紀錄;提供 --include-mock 與 --include-unknown 參數以納入對應資料,並在終端機與 outputs\summary.md 開頭標明排除筆數及各筆來源(真實 / mock / 未標記)。

## 6. Rubric(每項 1 到 5 分,整數)
- specificity 具體性:只評估素材內已有的事實是否寫得清楚(不得建議補素材外數據或未來承諾;若疑似編造則不得高於 3 分)
- sincerity 真誠度:有沒有空泛套話
- structure 結構:只評估是否有清楚的開場、經歷、動機、結尾邏輯流程(不得要求小標題、章節標題或條列)
- tone 語氣與格式:是否符合場合與字數

## 7. 硬規則(essay.yaml)
- 字數 400 到 1000(去除所有空白字元後計算)
- 段落數至少 4(以空行分段)
- required_keywords 可為空
- target_min_chars(預設 450)與 target_max_chars(預設 650)僅用於退回修改時提示模型調整字數,不影響硬規則通過判斷。

## 8. 設定檔(essay.yaml)必要欄位
- task_name
- draft_model、review_model(可設為不同模型,以減少自評偏高)
- pass_threshold、max_rounds
- target_min_chars、target_max_chars(選填,缺少時分別預設 450 與 650)
- prompts:check_material、plan、draft、revise、review
- hard_rules:min_chars、max_chars、min_paragraphs、required_keywords
- 所有提示詞需要求「一律使用繁體中文」

## 9. 錯誤處理
- 缺少 GROQ_API_KEY:印出清楚的中文錯誤訊息並結束
- 啟動檢查 draft_model / review_model:若為空或含「【」「在這裡填」字樣,印出中文錯誤並結束
- LLM 回傳前與 call_json 解析前,先移除 `<think>...</think>` 思考區塊
- LLM 回傳的 JSON 解析失敗:
  先嘗試擷取第一個 { 到最後一個 },仍失敗則重試,最多 2 次,再失敗才報錯
- 遇到 rate limit(HTTP 429):等待數秒後重試,最多 3 次,並印出提示
- 審稿 JSON 缺少必要欄位或分數不在 1 到 5 整數之間時,視為格式錯誤並重試;素材檢查 JSON 的 suggestions 欄位缺少時視為空清單

## 10. Mock 模式
- engine.py 與 baseline.py 皆提供 --mock 參數,不呼叫 API 也能測試流程
- mock 邏輯放在獨立函式,不可混入判斷邏輯
- engine.py 模擬分數:第 0 輪 3.0、第 1 輪 3.5、第 2 輪 4.25(四項整數 4, 4, 4, 5 平均大於 4.0 通過);baseline.py 模擬分數固定為 3.0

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

## 14. 修訂紀錄
- **任務 2.5**:新增 `target_min_chars`(450) 與 `target_max_chars`(650) 僅作退回修改提示,避免模型寫出超長大綱或修改時字數膨脹,硬規則門檻維持獨立不變。
- **任務 2.6**:訂定素材充分性判定標準並放寬過度退件(只要有 2 件以上具體經歷且目的明確即足夠),追問上限改為最多 2 題,且 `suggestions` 改為選填提示。
- **任務 3**:將硬規則最大字數由 800 放寬至 1000 並保留緩衝空間;完成對照組 `baseline.py`、實驗彙整 `summarize.py` 與說明文件 `README.md`,並將第 4 節與第 13 節狀態同步。
- **任務 3.1**:在 `engine.py` 與 `baseline.py` 寫出的 log 頂層新增 `mock` 布林欄位,`summarize.py` 預設僅統計 `mock == false` 紀錄並排除模擬與未標記舊資料,新增 `--include-mock` 與 `--include-unknown` 參數。
- **任務 3.2**:新增「禁止編造」規則(不得推測或新增素材外數據、人數與角色須完全一致),`review` 改為同時接收大綱、原始素材與當輪稿件(仍不帶入擬稿對話歷史)以檢查「疑似編造」,並統一結構與具體性評分標準以避免衝突。

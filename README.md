# APDetecter

偵測 AP 訊號（DeckLink SDI 輸入）**消失**或**跳到異常畫面**，自動把 vMix／OBS 的 Program 切到備援場景；AP 恢復穩定後再自動切回。

```
DeckLink Duo 2 (SDI) ──> vMix / OBS（AP 輸入）
                              │  截圖＋音量（API）
                              ▼
                         APDetecter：全黑／凍結／靜音／結束卡／出現 AP 標誌
                              │  切換 Program（API）
                              ▼
                         備援場景 ⇄ AP 場景　＋　webhook 通知、log、存證截圖
```

> DeckLink 的同一個輸入端口同時只能被一個程式開啟，所以 APDetecter 不直接讀 SDI，
> 而是向 vMix／OBS 要 **AP 輸入本身**的畫面（不是疊了 LOGO 的成品）。

## 多路 AP

DeckLink Duo 2 接了好幾路 AP、各放在不同場景時，在設定檔的 `feeds` 列出每一路：

```yaml
obs:
  feeds:
    - { scene: "場景",   source: "Blackmagic 裝置 2" }
    - { scene: "場景 2", source: "Blackmagic 裝置" }
  fallback_scene: "備援"
```

- 程式只檢查**節目正在播的那一路**。沒在播的那一路出現結束卡不會切，也不會多花讀字的 CPU。
- 異常時切到備援，恢復後**切回原本那一路**的場景。
- 節目不是任何一路 AP 時（導播切到別的畫面），程式暫停偵測。
- 監看模式會同時顯示每一路的數值，正在播的那一路會標「▶播出中」。

## 能偵測什麼

| 檢查 | 意思 | 預設規則 |
|---|---|---|
| `black` | 全黑（亮度低且幾乎沒有明暗變化） | 3 秒就切 |
| `frozen` + `silent` | 畫面凍結在最後一格而且沒聲音（SDI 斷線常見） | 8 秒 |
| `slate` | 畫面跟 `references/slates/` 裡的結束卡／彩條相似 | 2 秒 |
| `logo_present` | 左上角出現 AP 標誌（AP 正常畫面沒有，結束卡才有） | 2 秒（要先擷取標誌才會啟用） |
| `text` | 讀到 AP 結束卡的固定字樣（LIVE CHOICE、Coming Up、PLEASE MONITOR…） | 2 秒（要安裝 Tesseract 並開啟 `ocr_enabled`） |
| `frozen` | 畫面長時間不動 | 30 秒 |
| `source_error` | 讀不到 AP 輸入（vMix／OBS 沒回應、輸入名稱錯） | 5 秒 |

**單純靜音預設不會切**，因為聽證會休會常常沒聲音。規則可以在設定檔自由組合（`all_of` 內的檢查要同時成立）。

安全設計：

- **切出去快，切回來慢**：恢復後要穩定 `recover_seconds`（預設 10 秒）才切回，避免畫面來回跳。
- **不搶導播的手**：Program 不是 AP 時不會自動切走；導播手動切走備援後，程式就交還控制權。
- 每次切換都會寫 log、存一張 AP 截圖，有設 webhook 也會發通知。

## 打包版（建議）：一包同時支援 vMix／OBS

不用裝 Python、Tesseract，下載解壓縮就能用。設定檔用 `target: auto`：
程式自己判斷現在開的是 vMix 還是 OBS（vMix Web API 有回應 → vMix；OBS WebSocket 連接埠有開 → OBS），
軟體關掉（連續 `behavior.software_lost_s` 秒連不上，預設 15 秒）就重新尋找，換開另一套也會自動跟著換。

- 下載：GitHub 的 **Actions → Windows 打包** → 最新一次執行 → Artifacts 的 `APDetecter-windows`
  （推 `v` 開頭的 tag 時，也會發佈到 Releases）
- 用法見包內的 `README.txt`：`start.bat`（背景）、`stop.bat`、`status.bat`、`check.bat`（環境檢查）、
  `autostart-on.bat`（登入 Windows 自動啟動）等
- 打包內容：`apdetecter.exe`（PyInstaller）、`tesseract\`（只含英文語言檔）、`config.yaml`、批次檔
- 自己打包：Windows 上裝好 Python 與 Tesseract 後執行 `powershell -ExecutionPolicy Bypass -File packaging\build.ps1`

原始碼版也能用 `target: auto`，並新增 `python -m apdetecter check -c config.yaml` 檢查環境。

## 安裝（Windows 導播機，原始碼版）

1. 安裝 Python 3.10 以上（安裝時勾選「Add Python to PATH」）。
2. 在本資料夾執行：

   ```bat
   pip install -r requirements.txt
   ```

3. 複製 `config.example.yaml`：OBS 用的存成 `config.yaml`，vMix 用的存成 `config-vmix.yaml`（裡面的 `target` 改成 `vmix`）。
4. **讀字功能（建議）**：安裝 Tesseract OCR 的 Windows 版。常用的是 UB Mannheim 提供的安裝檔，
   請到 Tesseract 官方 GitHub 的說明頁找下載連結，安裝時保留英文語言檔即可。
   裝好後在設定檔填上路徑並開啟：

   ```yaml
   checks:
     ocr_enabled: true
     tesseract_cmd: 'C:\Program Files\Tesseract-OCR\tesseract.exe'
   ```

   啟動時如果找不到 Tesseract，程式會直接告訴你，不會默默失效。

### OBS 端設定

- 「工具 → WebSocket 伺服器設定」：勾選**啟用 WebSocket 伺服器**，記下連接埠與密碼，填進設定檔。
- 建一個**備援場景**（例如三立待機畫面），名稱填進 `fallback_scene`。
- DeckLink 來源的屬性裡，**不要勾選「不顯示時停用」**（Deactivate when not showing）。
  不然切到備援後 AP 來源會停止擷取，程式就看不到 AP 何時恢復。

### vMix 端設定

> vMix 請用 **`config-vmix.example.yaml`** 當範本（複製成 `config-vmix.yaml`），裡面只有 vMix 需要的設定。

- 「Settings → Web Controller」：確認已啟用（預設 8088）。有設密碼的話，請勾選允許本機軟體免登入。
- 新增一個**備援輸入**（圖片、影片循環或 Colour），標題填進 `fallback_input`。
- 建立 `snapshot_path` 所在的資料夾，例如 `C:\APDetecter\`。APDetecter 要跟 vMix 在**同一台電腦**執行，才讀得到截圖檔。
- LOGO 如果是用 Overlay 疊上去的，切到備援輸入時 LOGO 會保留。

## 使用步驟

### 1. 校正門檻（重要）

```bat
python -m apdetecter monitor -c config.yaml
```

畫面會每秒印出數值，例如：

```
NORMAL [ok] luma=92.4 luma_std=41.0 diff=3.512 audio_dbfs=-28.3
NORMAL [frozen] luma=88.1 luma_std=39.6 diff=0.104 audio_dbfs=-47.0
```

請特別觀察：

- **靜態遠景、主持人不動時**的 `diff`：`freeze_diff` 要設得比這個值小，不然會被誤判成凍結。
- **會場安靜、休會時**的 `audio_dbfs`：`silence_dbfs` 要設得比這個值低。
- **拔掉 SDI 線**時的數值：確認會出現 `black` 或 `frozen,silent`。

### 2. 擷取參考圖（選用，但很建議）

讓 AP 的結束卡或彩條出現在 AP 輸入上，執行：

```bat
python -m apdetecter capture -c config.yaml slate
```

會存到 `references/slates/`。可以存好幾張（不同的結束卡、彩條、待機畫面）。

**AP 標誌（建議）**：AP 正常直播畫面沒有標誌，結束卡左上角才有。在**結束卡出現時**執行：

```bat
python -m apdetecter capture -c config.yaml logo
```

再把 `checks.logo_template` 設成 `references/ap_logo.png`。之後不管結束卡上寫什麼字，只要左上角出現 AP 標誌就會切。
標誌位置不同的話，先調整 `checks.logo_region`。

### 3. 演練

```bat
python -m apdetecter run -c config.yaml --dry-run -v
```

演練模式只寫 log、發通知，**不會真的切換**。實際拔線、播結束卡，確認判斷正確。

### 4. 正式執行

雙擊 `run-obs.bat` 或 `run-vmix.bat`，或執行：

```bat
python -m apdetecter run -c config.yaml
```

- log 存在 `logs/apdetecter.log`，每天換一個檔、保留 30 天。平常只記錄切換、每 10 分鐘一行「運作中」；加 `-v` 才會記錄每秒的數值。
- 每次切換的截圖存在 `logs/evidence/`。
- 想開機自動執行，可以用 Windows「工作排程器」在登入時執行 bat 檔。

## 切到備援後自動中斷串流

```yaml
behavior:
  stop_streams: true
  stop_streams_after_s: 30
```

- 切到備援後，AP **持續 30 秒都沒恢復**才中斷串流；30 秒內恢復就切回 AP，串流不受影響。
- OBS：會停止「開始串流」的主串流，以及**多路串流外掛**等其他正在推流的輸出。**錄影、重播緩衝、虛擬攝影機不會停**。
- vMix：呼叫 `StopStreaming`，停止所有串流通道。
- 串流停掉就接不回來（YouTube 那場直播會結束），請先用演練模式確認判斷正確再打開。
- 想確認哪些輸出會被停，可以執行（只列出，不會停止任何東西）：

  ```bat
  python -m apdetecter outputs -c config.yaml
  ```

- 想實際測試中斷（會先列出要停的串流並要求輸入 yes 確認，請用測試串流）：

  ```bat
  python -m apdetecter stop-streams -c config.yaml
  ```

## 背景執行（沒有視窗）

| 檔案 | 用途 |
|---|---|
| `start-obs-hidden.bat` | 在背景啟動 OBS 用的監看（正式模式），不會留下視窗 |
| `start-vmix-hidden.bat` | 同上，vMix 用 |
| `status.bat` | 查看有沒有在執行、正式還是演練模式、最近 20 行紀錄 |
| `stop.bat` | 停止所有 APDetecter（背景的、有視窗的都會停） |

- 雙擊 `start-obs-hidden.bat` 後，會跳出一個小視窗顯示「已在背景執行」，5 秒後自動關閉。
- 同一份設定檔**不能同時開兩個**：已經在跑時再啟動會被拒絕，避免兩個程式搶著切場景。
- 背景執行時，log 每 10 分鐘會寫一行「運作中」；切換時會寫 WARNING。
- 啟動失敗（例如設定檔打錯）會寫進 `logs\apdetecter.log`，`status.bat` 也看得到。

**開機自動啟動**：按 `Win + R`，輸入 `shell:startup` 按 Enter，會打開「啟動」資料夾。
對 `start-obs-hidden.bat` 按右鍵 →「建立捷徑」，把捷徑移到這個資料夾。之後登入 Windows 就會自動在背景執行。

## 開發

```bash
pip install -e ".[dev]"
python -m pytest
```

測試包含純分析、狀態機，以及用假的 vMix HTTP 伺服器、假的 OBS WebSocket 伺服器做的端到端切換流程。

## 實例：AP「PLEASE MONITOR WEBSITE」結束卡

AP 沒有直播時會送出黑底白字的結束卡（左上 AP 標誌、右上 GMT 時鐘、下方 Live Choice 編號）。
用實際截圖測試的結果：

| 檢查 | 對這張結束卡 | 說明 |
|---|---|---|
| `slate`（結束卡比對） | ✅ 距離 0.02～0.03，正常畫面是 0.44（門檻 0.12） | **主要的偵測手段**。時鐘跳動、Live Choice 編號不同、畫質壓縮都認得 |
| `frozen` | ✅ 時鐘跳一分鐘時，畫面差異只有 0.08 | 結束卡沒聲音時，「凍結＋靜音」規則也會在 8 秒內觸發，當作第二道保險 |
| `black` | ❌ 有白字，不算全黑 | 正常，這張卡本來就不是黑畫面 |
| `logo_present`（出現 AP 標誌） | ✅ 兩種版型的結束卡 0.88～0.94，真實地圖畫面 0（門檻 0.6） | **最穩的手段**。會用不同大小搜尋，並驗證標誌是黑白、周圍是黑底，文字不同、版型不同的卡都抓得到 |

做法：在 AP 出現結束卡時執行 `capture slate`，或直接把截圖放進 `references/slates/`（任何解析度都可以）。
建議 `slate` 與 `logo_present` 兩種都開，互相備援。
只靠 `slate` 的話，**文字不同的卡**（例如 "LIVE COVERAGE HAS ENDED"）相似度只在門檻邊緣（約 0.12），要每種各存一張；
`logo_present` 沒有這個問題。

### 讀字（OCR）實測

| 畫面 | 讀到的字 | 判斷 |
|---|---|---|
| 「Coming Up」結束卡 | `Coming Up` | 切 |
| 「PLEASE MONITOR」結束卡（222 像素小圖） | `PLEASE MONITOR` | 切 |
| 真實地圖畫面、範例地圖畫面 | 只有雜訊 | 不切 |

小圖上的「Live Choice」會被讀成「Lrve Chorce」，所以預設規則會同時認好幾組字：
`LIVE CHOICE`、`COMING UP`、`PLEASE MONITOR`、`UPCOMING LIVE`、`AP.ORG/LIVE`，任一組讀到就算。
讀一次約 0.2～0.4 秒，所以預設每 2 秒讀一次（`ocr_interval_s`）。

**讀字和標誌偵測建議兩個都開**：兩者原理不同，一個漏掉另一個還能接住。

### 標誌偵測怎麼避免誤判

AP 不同版型的卡，標誌大小和位置不一樣（實測「PLEASE MONITOR」卡與「Coming Up」卡差了將近一倍），
所以程式會在左上角用 16 種大小去找標誌。只看形狀時，有紋理的畫面（例如地圖）偶爾會湊巧有 0.6 左右的相似度，
所以還要通過兩道驗證才算數：

- **標誌是黑白的**：彩度 ≤ `logo_max_saturation`（實測結束卡 0～23，地圖 50 以上）
- **周圍是黑底**：亮度 ≤ `logo_max_surround_luma`（實測結束卡 0～10，正常畫面 95 以上）

log 裡的 `logo_raw` 是只看形狀的分數，`logo_score` 是通過驗證後的分數，實際判斷看後者。

## OBS 也可以改用外掛

OBS 那台如果想用圖形介面設定、不跑本程式，請看 [docs/obs-advanced-scene-switcher.md](docs/obs-advanced-scene-switcher.md)。

## 已知限制

- **「跳到不同畫面」需要參考素材**：程式要先知道 AP 的結束卡長什麼樣（`slate`），或有 AP 標誌的參考圖（`logo_present`），才能判斷內容換掉了。沒有素材時只能抓到全黑、凍結、靜音。
- vMix 的音量計（`meterF1/F2`）可能受 AP 輸入的音量推桿或靜音影響。請不要把 AP 輸入靜音，正式使用前請實測。
- OBS 的音量來自 obs-websocket 的 `InputVolumeMeters` 事件。AP 來源沒有送出音訊時，會被視為靜音。
- vMix 的 `SnapshotInput` 截圖需要寫入磁碟，每秒一次對 SSD 沒有問題。

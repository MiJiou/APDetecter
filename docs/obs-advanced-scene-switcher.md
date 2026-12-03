# OBS：用 Advanced Scene Switcher 偵測 AP 結束卡並自動切場景

適用：OBS 那台導播機，不想跑 APDetecter、想用圖形介面設定時。
（vMix 沒有這種外掛，vMix 那台請用 APDetecter。）

> 外掛的選單名稱會隨版本調整。以下名稱以外掛英文介面為準，與你們畫面不同時，請以實際選單為準。
> 正式使用前，請照第 6 節先測試。

外掛頁面：<https://obsproject.com/forum/resources/advanced-scene-switcher.395/>

---

## 1. 判斷依據

用真實畫面確認過，AP 的結束卡有幾個固定特徵，正常直播畫面沒有：

| 特徵 | 「PLEASE MONITOR」卡 | 「Coming Up」卡 |
|---|---|---|
| 文字 `LIVE CHOICE`（左下） | ✅ | ✅ |
| 文字 `PLEASE MONITOR` / `Coming Up` | ✅ | ✅ |
| 左上角 AP 標誌 | ✅（較大） | ✅（較小） |
| 黑底、幾乎不動 | ✅ | ✅ |

**主要用讀字（OCR）**：不受版型、標誌大小影響。
**標誌圖片比對當備援**：這個外掛的圖片比對只認固定大小，不同版型要各存一張。

---

## 2. 事前準備

1. 安裝外掛（安裝方式見外掛頁面）。重開 OBS 後，選單 **Tools（工具）→ Advanced Scene Switcher** 要看得到。
   打開 **Macro** 分頁 → 新增條件 → **Video** → 檢查類型下拉選單裡要有 **OCR**。沒有的話請更新外掛。
2. 場景：
   - **AP**：正常播出 AP 的場景（DeckLink 來源＋三立 LOGO）。
   - **備援**：異常時要切過去的場景（例如三立待機畫面）。
3. DeckLink 來源的屬性裡，**不要勾「不顯示時停用」**（Deactivate when not showing）。
   不然切到備援後 AP 來源就停止擷取，外掛看不到 AP 何時恢復。
4. **General** 分頁：
   - 按 **Start**，讓外掛處於執行中。
   - 建議把啟動方式設為 **On startup of OBS: Always start the scene switcher**。
   - 檢查間隔（**Check interval**，預設約 300 ms）建議改成 **1000 ms**。OCR 很吃 CPU，不需要每秒讀好幾次。

---

## 3. 巨集一：AP 出現結束卡 → 切到備援

在 **Macro** 分頁按 **+**，名稱：`AP結束卡_切備援`。

### 條件

**條件 1：目前播的是 AP 場景**
- 類型：**Scene**
- 選 **Current scene is** → `AP`
- 用意：導播已經手動切到別的畫面時，不要去搶。

**條件 2：讀到結束卡文字**（邏輯選 **And**）
- 類型：**Video**
- 來源：選 **Source** → AP 的 DeckLink 來源。**不要選 OBS 的主輸出**，主輸出疊了 LOGO。
- 檢查類型：**OCR**
- 要比對的文字：

  ```
  LIVE\s*CHOICE|COMING\s*UP|PLEASE\s*MONITOR|UPCOMING\s*LIVE
  ```

- 勾選 **Use regular expressions**（使用正規表示式）。有「不分大小寫」的選項也請勾選。
- **Text color**（文字顏色）：**白色**。
- **Color threshold**（顏色容許值）：先用預設值，讀不到再調高。
- **Page segmentation mode**：選 **Sparse text**（零散文字）。沒有這個選項就用預設。
- **Language**：`eng`。
- 點時鐘圖示加持續時間：**For at least 2 seconds**。

**條件 3（選用，備援）：標誌圖片比對**（邏輯選 **Or**）
- 類型：**Video** → 同一個 AP 來源 → 檢查類型 **matches**
- 圖片：從結束卡截下來的 AP 標誌（只截標誌本身，從 SDI 原尺寸畫面截）。
- 勾選 **Use pattern matching**，門檻先設 **0.9**。
- 勾選 **Check area**，框左上角約四分之一的範圍。
- 持續時間：**For at least 2 seconds**。
- 不同版型的卡標誌大小不同，請每種各做一條，都用 **Or** 接起來。

> 「And」「Or」的先後順序會影響結果。最保險的做法是：條件 1 用 **If**，
> 讀字和標誌比對這兩類各自做成**獨立的巨集**（巨集一 A、巨集一 B），每條巨集都是「AP 場景 And 某一種偵測」。

### 動作

- 類型：**Switch scene**
- 場景：`備援`
- 轉場：淡入淡出（Fade），300 ms

### 選項

- 勾選 **Perform actions only on condition change**（條件從不成立變成成立時才執行一次）。

---

## 4. 巨集二：AP 恢復 → 切回 AP

名稱：`AP恢復_切回`

### 條件

**條件 1：目前停在備援**
- 類型：**Scene** → **Current scene is** → `備援`
- 用意：導播已經手動切走時，不要再切回去。

**條件 2：讀不到結束卡文字**（邏輯選 **And not**）
- 跟巨集一的條件 2 完全一樣（Video → AP 來源 → OCR → 同一段文字）
- 持續時間：**For at least 10 seconds**

### 動作

- **Switch scene** → `AP`，淡入淡出 300 ms

### 選項

- 勾選 **Perform actions only on condition change**。

> ⚠️ **一定要測**：「And not」加上「持續時間」時，外掛是先算持續時間再反向，還是反過來，
> 不同版本行為可能不同。請照第 6 節實測「結束卡還在時不會切回」「結束卡消失 10 秒後才切回」。
> 如果行為不對，可以改用外掛的「條件不成立時執行的動作」（else），或剛開始先不做巨集二，由人手動切回。

---

## 5. 巨集三（選用）：AP 斷線變黑畫面或凍結

AP 的 SDI 線被拔掉、訊號源掛掉時，不一定會出現結束卡。可以加一條：

- **Scene** → Current scene is `AP`
- **And** **Video** → AP 來源 → 檢查類型 **has not changed**，持續 **8 seconds**
- **And** **Audio** → AP 來源 → **Output volume below -60 dB**，持續 **8 seconds**
- 動作：**Switch scene** → `備援`

畫面凍結和沒聲音**同時**成立才切。單看沒聲音，聽證會休會時會誤切。

---

## 6. 測試方法（正式使用前必做）

不用等真的斷訊。用 AP 結束卡的截圖或錄影來模擬：

1. 在 **AP** 場景暫時加一個 **Media Source**，播放一段「AP 正常畫面 → 切到結束卡」的錄影。
   也可以用 **Image** 來源放結束卡截圖。
2. 把巨集裡的來源暫時改成這個測試來源。
3. 確認：
   - [ ] 結束卡出現約 2 秒後，Program 切到 **備援**。
   - [ ] 結束卡還在時，**不會**切回 AP。
   - [ ] 結束卡消失、恢復正常畫面約 10 秒後，才切回 **AP**。
   - [ ] 導播手動切到其他場景時，巨集不會亂切。
   - [ ] 正常 AP 直播（尤其是有字幕、圖卡的畫面）跑一整場，都沒有誤切。
4. 測完把來源改回 DeckLink 來源。

---

## 7. 與 APDetecter 一起用時

**同一台 OBS 不要讓外掛和 APDetecter 同時負責切換**，兩邊都會切，很難判斷是誰切的。建議：

- 外掛負責切換。
- APDetecter 用演練模式在旁邊跑，只負責通知、log、存證截圖：

  ```bat
  python -m apdetecter run -c config.yaml --dry-run
  ```

---

## 8. 開播前檢查

- [ ] 外掛狀態是 **Active / Running**（General 分頁）。
- [ ] 巨集一、巨集二都有勾選、沒有暫停。
- [ ] 巨集裡的來源是 **AP 的 DeckLink 來源**，不是測試來源，也不是主輸出。
- [ ] DeckLink 來源沒有勾「不顯示時停用」。

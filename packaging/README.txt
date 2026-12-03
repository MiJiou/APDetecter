APDetecter 打包版（vMix／OBS 共用）
==================================================

不用安裝 Python、不用安裝 Tesseract，整個資料夾放到 C:\APDetecter 就能用。
程式會自己判斷現在開的是 vMix 還是 OBS；中途關掉 vMix 改開 OBS 也會自動跟著換。


■ 第一次使用
--------------------------------------------------
1. 把整個資料夾解壓縮到 C:\APDetecter（路徑不要有中文比較保險）。
   如果 Windows 跳出「已封鎖」：在 zip 檔按右鍵 → 內容 → 勾「解除封鎖」→ 再解壓縮。

2. 把舊資料夾的 AP 標誌參考圖複製過來：
     舊的 references\ap_logo.png  →  這個資料夾的 references\ap_logo.png
   （有存結束卡參考圖的話，references\slates 裡的圖也一起複製）
   沒有舊的也可以：等 AP 結束卡出現時，雙擊 capture-logo.bat 重新擷取。

3. 確認 config.yaml 裡的名稱和你的軟體一致（已經填好你們現在用的）：
     vMix：DeckLink Duo (1) 1、DeckLink Duo (3) 3，備援「20200514_LIVE直播空版_1920x1080.png」
     OBS ：場景／Blackmagic 裝置 2、場景 2／Blackmagic 裝置，備援「備援」

4. 開 vMix 或 OBS 其中一套，雙擊 check.bat，全部打勾就可以了。


■ 平常使用
--------------------------------------------------
  start.bat           開始（背景執行，沒有視窗）
  stop.bat            停止
  status.bat          看是否在執行、最近的紀錄
  autostart-on.bat    設定「開機登入後自動啟動」（之後就不用每次按 start.bat）
  autostart-off.bat   取消開機自動啟動

  先開 start.bat、還是先開 vMix／OBS 都可以：程式會等到其中一套開啟才開始監看。


■ 測試與校正（會開視窗，關掉視窗就停止）
--------------------------------------------------
  check.bat              檢查設定檔、參考圖、讀字、vMix／OBS 有沒有開
  monitor.bat            只看即時數值，不會切換
  dry-run.bat            演練：照常判斷，但不會真的切換、不會中斷串流
  run-console.bat        正式執行，但有視窗可以看
  capture-logo.bat       AP 結束卡出現時執行，擷取 AP 標誌
  capture-slate.bat      AP 結束卡／彩條出現時執行，存成參考圖
  stop-streams-test.bat  立刻中斷所有串流一次（會先問你確認）

  ⚠️ 背景執行中不要再開 run-console.bat／dry-run.bat（會提示已經在執行）。
     要用演練模式，先 stop.bat 停掉背景的。


■ 設定
--------------------------------------------------
  改 config.yaml（用記事本開，存檔時選 UTF-8），改完要 stop.bat → start.bat 才會生效。
  切換後自動中斷串流：把 behavior 底下的 stop_streams 改成 true。
  紀錄檔在 logs\apdetecter.log，每次切換的截圖在 logs\evidence。

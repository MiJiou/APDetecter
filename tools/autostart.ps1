# 開機（登入 Windows）時自動在背景啟動 APDetecter。由 autostart-on.bat / autostart-off.bat 呼叫。
param([switch]$Enable)
$root = Split-Path $PSScriptRoot -Parent
$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'APDetecter.lnk'

if ($Enable) {
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($lnk)
    $s.TargetPath = (Get-Command powershell).Source
    $s.Arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $PSScriptRoot 'start.ps1') + '" -Config config.yaml -Quiet'
    $s.WorkingDirectory = $root
    $s.WindowStyle = 7  # 最小化
    $s.Save()
    Write-Host "● 已設定：登入 Windows 時自動在背景啟動 APDetecter。" -ForegroundColor Green
    Write-Host "  vMix／OBS 還沒開也沒關係，程式會等到其中一套開啟再開始監看。"
    Write-Host "  （捷徑位置：$lnk）"
} else {
    if (Test-Path $lnk) {
        Remove-Item $lnk
        Write-Host "已取消開機自動啟動（目前在執行的不受影響，要停止請用 stop.bat）。" -ForegroundColor Yellow
    } else {
        Write-Host "原本就沒有設定開機自動啟動。"
    }
}
Read-Host "按 Enter 關閉"

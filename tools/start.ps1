# 在背景啟動 APDetecter（沒有視窗）。由 start-obs-hidden.bat / start-vmix-hidden.bat 呼叫。
param([string]$Config = 'config.yaml')
Set-Location (Split-Path $PSScriptRoot -Parent)

function Get-APDetecter {
    Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "*-m apdetecter run*-c $Config*" }
}

if (Get-APDetecter) {
    Write-Host "APDetecter（$Config）已經在執行了，不用重複啟動。" -ForegroundColor Yellow
    Start-Sleep -Seconds 5
    exit 0
}

$pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
if (-not $pyw) {
    Write-Host "找不到 pythonw，請確認安裝 Python 時有勾選「Add Python to PATH」。" -ForegroundColor Red
    Read-Host "按 Enter 關閉"
    exit 1
}

Start-Process -FilePath $pyw -ArgumentList @('-m', 'apdetecter', 'run', '-c', $Config) -WorkingDirectory (Get-Location) -WindowStyle Hidden
Write-Host "啟動中，請稍候..."
Start-Sleep -Seconds 4

if (Get-APDetecter) {
    Write-Host "● APDetecter 已在背景執行（$Config）。" -ForegroundColor Green
    Write-Host "  查看狀態：雙擊 status.bat　停止：雙擊 stop.bat"
    Write-Host "  這個視窗 5 秒後自動關閉。"
    Start-Sleep -Seconds 5
} else {
    Write-Host "啟動失敗，最近的紀錄：" -ForegroundColor Red
    if (Test-Path 'logs\apdetecter.log') { Get-Content 'logs\apdetecter.log' -Tail 10 -Encoding UTF8 }
    Read-Host "按 Enter 關閉"
    exit 1
}

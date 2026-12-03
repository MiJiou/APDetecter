# 在背景啟動 APDetecter（沒有視窗）。由 start*.bat 呼叫。
# 打包版：資料夾裡有 apdetecter.exe 就用它；原始碼版：用 pythonw -m apdetecter。
param([string]$Config = 'config.yaml', [switch]$Quiet)  # -Quiet：開機自動啟動用，不等待、不顯示
Set-Location (Split-Path $PSScriptRoot -Parent)

function Get-APDetecter {
    Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -match '(-m apdetecter|apdetecter\.exe"?)\s+run' -and $_.CommandLine -match ('-c\s+"?' + [regex]::Escape($Config))
    }
}

if (Get-APDetecter) {
    Write-Host "APDetecter（$Config）已經在執行了，不用重複啟動。" -ForegroundColor Yellow
    if (-not $Quiet) { Start-Sleep -Seconds 5 }
    exit 0
}

if (-not (Test-Path $Config)) {
    Write-Host "找不到設定檔 $Config" -ForegroundColor Red
    if (-not $Quiet) { Read-Host "按 Enter 關閉" }
    exit 1
}

$exe = Join-Path (Get-Location) 'apdetecter.exe'
if (Test-Path $exe) {
    Start-Process -FilePath $exe -ArgumentList @('run', '-c', $Config) -WorkingDirectory (Get-Location) -WindowStyle Hidden
} else {
    $pyw = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
    if (-not $pyw) {
        Write-Host "找不到 pythonw，請確認安裝 Python 時有勾選「Add Python to PATH」。" -ForegroundColor Red
        Read-Host "按 Enter 關閉"
        exit 1
    }
    Start-Process -FilePath $pyw -ArgumentList @('-m', 'apdetecter', 'run', '-c', $Config) -WorkingDirectory (Get-Location) -WindowStyle Hidden
}
if ($Quiet) { exit 0 }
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

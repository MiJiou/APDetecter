# 停止所有在執行的 APDetecter（包含有視窗的、背景的、演練模式的）。由 stop.bat 呼叫。
Set-Location (Split-Path $PSScriptRoot -Parent)
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '(-m apdetecter|apdetecter\.exe"?)\s+run' }
if (-not $procs) {
    Write-Host "目前沒有在執行的 APDetecter。"
} else {
    foreach ($p in $procs) {
        Stop-Process -Id $p.ProcessId -Force
        Write-Host "已停止 APDetecter（PID $($p.ProcessId)）" -ForegroundColor Yellow
    }
    if (Test-Path 'logs') {
        Add-Content -Path 'logs\apdetecter.log' -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') INFO 已用 stop.bat 停止" -Encoding UTF8
    }
}
Read-Host "按 Enter 關閉"

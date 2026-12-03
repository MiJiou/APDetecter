# 顯示 APDetecter 是否在執行，以及最近的紀錄。由 status.bat 呼叫。
Set-Location (Split-Path $PSScriptRoot -Parent)
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '(-m apdetecter|apdetecter\.exe"?)\s+run' }
if ($procs) {
    Write-Host "● APDetecter 執行中" -ForegroundColor Green
    foreach ($p in $procs) {
        $mode = if ($p.CommandLine -like '*--dry-run*') { '演練模式（不會真的切換）' } else { '正式模式' }
        $cfg = if ($p.CommandLine -match '-c\s+(\S+)') { $Matches[1] } else { 'config.yaml' }
        $win = switch ($p.Name) { 'pythonw.exe' { '背景' } 'apdetecter.exe' { '打包版' } default { '有視窗' } }
        Write-Host ("   {0}｜{1}｜設定檔 {2}｜啟動於 {3}｜PID {4}" -f $mode, $win, $cfg, $p.CreationDate, $p.ProcessId)
    }
} else {
    Write-Host "○ APDetecter 沒有在執行（AP 異常時不會自動切換）" -ForegroundColor Red
}
Write-Host ""
if (Test-Path 'logs\apdetecter.log') {
    Write-Host "最近 20 行紀錄（每 10 分鐘會有一行「運作中」，切換時會有 WARNING）："
    Write-Host "------------------------------------------------------------"
    Get-Content 'logs\apdetecter.log' -Tail 20 -Encoding UTF8
}
Write-Host ""
Read-Host "按 Enter 關閉"

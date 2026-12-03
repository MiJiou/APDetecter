# 在 Windows 上打包成單一資料夾：apdetecter.exe（不用裝 Python）＋ Tesseract ＋ 設定檔 ＋ 啟動／停止批次檔。
# GitHub Actions 會自動執行；要在自己電腦上打包：先安裝 Python 3.10+ 與 Tesseract，再執行
#   powershell -ExecutionPolicy Bypass -File packaging\build.ps1
param(
    [string]$Tesseract = 'C:\Program Files\Tesseract-OCR',
    [string]$Out = 'dist\APDetecter'
)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)

python -m pip install --upgrade pip
python -m pip install -r requirements.txt pyinstaller
if ($LASTEXITCODE) { throw 'pip install 失敗' }

python -m PyInstaller --noconfirm --clean --onedir --console --name apdetecter `
    --collect-submodules apdetecter --distpath dist\pyi --workpath build\pyi --specpath build `
    packaging\entry.py
if ($LASTEXITCODE) { throw 'PyInstaller 失敗' }

if (Test-Path $Out) { Remove-Item $Out -Recurse -Force }
New-Item $Out -ItemType Directory | Out-Null
Copy-Item dist\pyi\apdetecter\* $Out -Recurse

# Tesseract：只留英文與版面偵測的語言檔
if (-not (Test-Path "$Tesseract\tesseract.exe")) { throw "找不到 $Tesseract\tesseract.exe" }
Copy-Item $Tesseract "$Out\tesseract" -Recurse
Get-ChildItem "$Out\tesseract\tessdata\*.traineddata" |
    Where-Object { $_.Name -notin @('eng.traineddata', 'osd.traineddata') } | Remove-Item
Get-ChildItem "$Out\tesseract" -Filter 'tesseract-uninstall*.exe' | Remove-Item

Copy-Item packaging\config.yaml $Out
Copy-Item packaging\README.txt $Out
Copy-Item packaging\bat\*.bat $Out
New-Item "$Out\tools" -ItemType Directory | Out-Null
Copy-Item tools\*.ps1 "$Out\tools"
New-Item "$Out\references\slates" -ItemType Directory -Force | Out-Null
New-Item "$Out\docs" -ItemType Directory | Out-Null
Copy-Item docs\*.md "$Out\docs"

$zip = 'dist\APDetecter-windows.zip'
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path $Out -DestinationPath $zip
Write-Host "完成：$Out 與 $zip"

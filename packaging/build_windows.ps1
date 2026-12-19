# =============================================================================
#  Windows 打包脚本（Nuitka standalone）
#  目标环境：Windows 10/11 x64 + Python 3.11 x64 + PySide6
#
#  用法（PowerShell 5.1 / 7 均可）：
#    powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
#    powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 -Installer
#    powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1 -WithTests -Installer
#
#  说明：本脚本只做打包，不修改应用源码；版本号取自 core\io\sidecar.py 的
#        APP_VERSION（单一来源），去掉 -mvp 之类后缀后补足 4 段用于文件版本。
# =============================================================================

[CmdletBinding()]
param(
    [string]$PythonExe = "python",
    [string]$Version = "",
    [switch]$Installer,
    [switch]$WithTests,
    [switch]$NoClean,
    [string]$ISCC = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step([string]$Text) { Write-Host "`n=== $Text ===" -ForegroundColor Cyan }
function Fail([string]$Text) { Write-Host "[ERROR] $Text" -ForegroundColor Red; exit 1 }

# ---------------------------------------------------------------- 环境检查
Step "Check environment"
if ($env:OS -ne "Windows_NT") {
    Fail "This script must run on Windows 10/11 (current OS: $($env:OS)). Nuitka cannot cross-compile."
}

$pyVersion = $null
try {
    $pyVersion = & $PythonExe -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
} catch {
    Fail "Python not found: '$PythonExe'. Install Python 3.11 x64 or pass -PythonExe <path>."
}
if (-not $pyVersion) { Fail "Python not found: '$PythonExe'. Install Python 3.11 x64 or pass -PythonExe <path>." }
Write-Host "Python : $pyVersion ($PythonExe)"
if (-not $pyVersion.StartsWith("3.11.")) {
    Write-Host "[WARN] Recommended Python is 3.11.x, current is $pyVersion" -ForegroundColor Yellow
}

$arch = & $PythonExe -c "import struct; print(struct.calcsize('P') * 8)"
if ($arch -ne "64") { Fail "64-bit Python is required for a 64-bit build (current: $arch-bit)." }

# Nuitka 4.x 移除了 nuitka.__version__，统一改用包元数据读取（兼容 2.x/3.x/4.x）
$nuitkaVersion = & $PythonExe -c "import importlib.metadata as m; print(m.version('nuitka'))" 2>$null | Select-Object -First 1
if (-not $nuitkaVersion) {
    Fail "Nuitka not installed. Run: $PythonExe -m pip install -r requirements.txt -r requirements-dev.txt nuitka zstandard ordered-set"
}
Write-Host "Nuitka : $nuitkaVersion"
$nuitkaParts = @($nuitkaVersion.Split(".") | ForEach-Object { if ($_ -match '^\d+$') { [int]$_ } else { 0 } })
$nuitkaMajor = if ($nuitkaParts.Count -ge 1) { $nuitkaParts[0] } else { 0 }
$nuitkaMinor = if ($nuitkaParts.Count -ge 2) { $nuitkaParts[1] } else { 0 }
if ($nuitkaMajor -lt 2 -or ($nuitkaMajor -eq 2 -and $nuitkaMinor -lt 4)) {
    Fail "Nuitka >= 2.4 required (--windows-console-mode). Current: $nuitkaVersion. Run: $PythonExe -m pip install -U nuitka"
}

$qtCheck = & $PythonExe -c "import PySide6, cv2, numpy, PIL; print(PySide6.__version__)" 2>$null
if (-not $qtCheck) { Fail "Runtime dependencies missing. Run: $PythonExe -m pip install -r requirements.txt" }
Write-Host "PySide6: $qtCheck"

# ---------------------------------------------------------------- 版本号
if (-not $Version) {
    $line = Select-String -Path (Join-Path $Root "core\io\sidecar.py") -Pattern 'APP_VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
    if (-not $line) { Fail "Cannot read APP_VERSION from core\io\sidecar.py" }
    $Version = $line.Matches[0].Groups[1].Value -replace "[-+].*$", ""
}
$parts = @($Version.Split(".") | ForEach-Object { if ($_ -match '^\d+$') { $_ } else { "0" } })
while ($parts.Count -lt 4) { $parts += "0" }
$FileVersion = ($parts[0..3] -join ".")
Write-Host "Version: $Version (file version $FileVersion)"

# ---------------------------------------------------------------- 测试（可选）
if ($WithTests) {
    Step "Run tests"
    $env:QT_QPA_PLATFORM = "offscreen"
    & $PythonExe -m pytest tests -q
    if ($LASTEXITCODE -ne 0) { Fail "Tests failed, packaging aborted." }
    Remove-Item Env:\QT_QPA_PLATFORM
}

# ---------------------------------------------------------------- 清理
$DistDir = Join-Path $Root "dist"
$TargetDist = Join-Path $DistDir "AncientBookDeskew.dist"
if (-not $NoClean) {
    Step "Clean previous output"
    if (Test-Path $TargetDist) { Remove-Item $TargetDist -Recurse -Force }
    foreach ($d in Get-ChildItem $DistDir -Directory -ErrorAction SilentlyContinue) {
        if ($d.Name -like "*.dist") { Remove-Item $d.FullName -Recurse -Force }
    }
    if (Test-Path (Join-Path $Root "dist\installer")) { Remove-Item (Join-Path $Root "dist\installer") -Recurse -Force }
} else {
    Step "Skip cleaning (-NoClean)"
}

# ---------------------------------------------------------------- Nuitka
Step "Build with Nuitka (standalone, PySide6 plugin)"
$icon = Join-Path $PSScriptRoot "app.ico"
$report = Join-Path $DistDir "nuitka-report.xml"
# Nuitka 的编译缓存固定放在 %LOCALAPPDATA%\Nuitka\Nuitka\Cache（无 --cache-dir 选项）；
# CI 想加速可缓存该目录
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null

$nuitkaArgs = @(
    "-m", "nuitka",
    "--standalone",
    "--assume-yes-for-downloads",
    "--enable-plugin=pyside6",
    "--windows-console-mode=disable",
    "--company-name=FengZheng",
    "--product-name=AncientBookDeskew",
    "--file-description=Ancient book scan deskew tool",
    "--copyright=Copyright (c) FengZheng",
    "--file-version=$FileVersion",
    "--product-version=$FileVersion",
    "--output-dir=$DistDir",
    "--output-filename=AncientBookDeskew.exe",
    "--report=$report",
    "--include-package=app",
    "--include-package=core",
    "--include-package=ui",
    "--nofollow-import-to=tests",
    "--nofollow-import-to=pytest",
    "--nofollow-import-to=scipy",
    "--nofollow-import-to=matplotlib",
    "--nofollow-import-to=IPython",
    "--nofollow-import-to=tkinter"
)
if (Test-Path $icon) { $nuitkaArgs += "--windows-icon-from-ico=$icon" }
else { Write-Host "[WARN] packaging\app.ico not found, build without custom icon" -ForegroundColor Yellow }

$nuitkaArgs += "run.py"
$started = Get-Date
& $PythonExe @nuitkaArgs
if ($LASTEXITCODE -ne 0) { Fail "Nuitka build failed (exit $LASTEXITCODE). See output above." }
$elapsed = [int]((Get-Date) - $started).TotalSeconds

# ---------------------------------------------------------------- 规范化输出目录
Step "Normalize output"
$built = @(Get-ChildItem $DistDir -Directory -Filter "*.dist" -ErrorAction SilentlyContinue)
if ($built.Count -eq 1 -and $built[0].FullName -ne $TargetDist) {
    Move-Item $built[0].FullName $TargetDist -Force
}
if (-not (Test-Path $TargetDist)) { Fail "Standalone folder not found: $TargetDist" }

$exe = Join-Path $TargetDist "AncientBookDeskew.exe"
if (-not (Test-Path $exe)) {
    $fallback = Get-ChildItem $TargetDist -Filter "*.exe" | Select-Object -First 1
    if ($fallback) {
        Write-Host "[WARN] Renaming $($fallback.Name) -> AncientBookDeskew.exe" -ForegroundColor Yellow
        Rename-Item $fallback.FullName "AncientBookDeskew.exe"
        $exe = Join-Path $TargetDist "AncientBookDeskew.exe"
    }
}
if (-not (Test-Path $exe)) { Fail "Executable not found in $TargetDist" }

$sizeMb = [math]::Round(((Get-ChildItem $TargetDist -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host "Executable : $exe"
Write-Host "Folder size: $sizeMb MB"
Write-Host "Build time : $elapsed s"
Write-Host "SHA256(exe): $((Get-FileHash $exe -Algorithm SHA256).Hash)"

# 冒烟：无头启动 3 秒后强制结束（确认 Qt 平台插件与依赖齐全）
Step "Smoke test (3s launch)"
$env:QT_QPA_PLATFORM = "windows"
$proc = Start-Process -FilePath $exe -PassThru
Start-Sleep -Seconds 3
$proc.Refresh()
if ($proc.HasExited) {
    Write-Host "[WARN] App exited within 3s (exit code $($proc.ExitCode)); check dist\AncientBookDeskew.dist for logs" -ForegroundColor Yellow
} else {
    Write-Host "App is running (pid $($proc.Id)) - OK"
    Stop-Process -Id $proc.Id -Force
}
Remove-Item Env:\QT_QPA_PLATFORM -ErrorAction SilentlyContinue

# ---------------------------------------------------------------- 安装包
if ($Installer) {
    Step "Build Inno Setup installer"
    if (-not (Test-Path $ISCC)) {
        Fail "ISCC.exe not found: $ISCC`nInstall Inno Setup 6 or pass -ISCC <path>."
    }
    $iss = Join-Path $PSScriptRoot "installer.iss"
    & $ISCC "/DAppVersion=$Version" "/DFileVersion=$FileVersion" $iss
    if ($LASTEXITCODE -ne 0) { Fail "Inno Setup compile failed (exit $LASTEXITCODE)." }
    $setup = Get-ChildItem (Join-Path $DistDir "installer") -Filter "*.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $setup) { Fail "Installer output not found in dist\installer" }
    $setupMb = [math]::Round($setup.Length / 1MB, 1)
    Write-Host "Installer  : $($setup.FullName) ($setupMb MB)"
    Write-Host "SHA256     : $((Get-FileHash $setup.FullName -Algorithm SHA256).Hash)"
}

Step "Done"
Write-Host "Standalone : $TargetDist"
if ($Installer) { Write-Host "Installer  : $(Join-Path $DistDir 'installer')" }

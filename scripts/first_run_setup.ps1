param(
    [ValidateSet("", "official", "tuna", "aliyun")]
    [string]$Mirror = "",
    [switch]$NoOpen
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Host.UI.RawUI.WindowTitle = "Coton (Course to Notes) - 首次运行环境初始化"

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

Write-Host "=====================================================" -ForegroundColor Green
Write-Host "  Coton (Course to Notes) - 首次环境初始化" -ForegroundColor Green
Write-Host "=====================================================" -ForegroundColor Green
Write-Host ""
Write-Host "检测到你是首次从源码包运行，本向导将自动完成："
Write-Host "  1. 准备独立的 Python 3.11 虚拟环境（不污染系统环境）"
Write-Host "  2. 安装轻量基础运行依赖（不含 CUDA/Whisper，可在网页内按需选装）"
Write-Host "  3. 完成后自动无黑框启动工作台，今后双击将直接秒开网页"
Write-Host ""

if (-not $Mirror) {
    Write-Host "请选择依赖下载网络源：" -ForegroundColor Cyan
    Write-Host "  [1] 官方默认源（PyPI，适合有代理或海外网络）"
    Write-Host "  [2] 国内清华镜像（TUNA，适合校园网直连）"
    Write-Host "  [3] 国内阿里云镜像（Aliyun）"
    $choice = Read-Host "请输入选项编号（直接回车默认选 1）"
    switch ($choice.Trim()) {
        "2" { $Mirror = "tuna" }
        "3" { $Mirror = "aliyun" }
        default { $Mirror = "official" }
    }
}

$IndexUrl = ""
if ($Mirror -eq "tuna") {
    $IndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"
} elseif ($Mirror -eq "aliyun") {
    $IndexUrl = "https://mirrors.aliyun.com/pypi/simple/"
}

function Find-RealPython311 {
    $candidates = @()
    foreach ($cmd in @("python3.11", "python", "py")) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found -and $found.Source -notlike "*WindowsApps*") {
            $candidates += $found.Source
        }
    }
    foreach ($dir in @("D:\python", "C:\Python311", "$env:LOCALAPPDATA\Programs\Python\Python311", "$env:LOCALAPPDATA\Programs\Python\Python312")) {
        $p = Join-Path $dir "python.exe"
        if (Test-Path $p) { $candidates += $p }
    }
    foreach ($exe in ($candidates | Select-Object -Unique)) {
        try {
            $ver = & $exe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
            if ($ver -match '^3\.(1[1-9]|[2-9]\d)$') {
                return $exe
            }
        } catch {}
    }
    return $null
}

function Ensure-UvBinary {
    $uvDir = Join-Path $Root ".tools\uv"
    $uvExe = Join-Path $uvDir "uv.exe"
    if (Test-Path $uvExe) { return $uvExe }
    $sysUv = Get-Command uv -ErrorAction SilentlyContinue
    if ($sysUv) { return $sysUv.Source }

    Write-Host ""
    Write-Host "[1/3] 正在下载轻量环境引擎 uv..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $uvDir | Out-Null
    $zipPath = Join-Path $uvDir "uv-win64.zip"
    $uvUrl = "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $uvUrl -OutFile $zipPath -UseBasicParsing
    Expand-Archive -Path $zipPath -DestinationPath $uvDir -Force
    Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
    $found = Get-ChildItem -Path $uvDir -Recurse -Filter "uv.exe" | Select-Object -First 1
    if ($found -and $found.FullName -ne $uvExe) {
        Move-Item $found.FullName $uvExe -Force
    }
    if (-not (Test-Path $uvExe)) {
        throw "未能成功解压 uv.exe，请检查网络或改用 Releases 便携绿色包。"
    }
    return $uvExe
}

$VenvDir = Join-Path $Root ".coton-venv"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvPyw = Join-Path $VenvDir "Scripts\pythonw.exe"
$ReadyMarker = Join-Path $VenvDir ".coton-ready"

# Keep all uv-downloaded Python, caches, and temp files inside Coton's folder (zero C: drive bloat)
$ToolsDir = Join-Path $Root ".tools"
$UvPythonDir = Join-Path $ToolsDir "python"
$UvCacheDir = Join-Path $ToolsDir "uv-cache"
$PipCacheDir = Join-Path $ToolsDir "pip-cache"
$SetupTmpDir = Join-Path $Root "data\tmp"
New-Item -ItemType Directory -Force -Path $ToolsDir, $UvPythonDir, $SetupTmpDir | Out-Null
$env:UV_PYTHON_INSTALL_DIR = $UvPythonDir
$env:UV_CACHE_DIR = $UvCacheDir
$env:PIP_CACHE_DIR = $PipCacheDir
$env:PIP_NO_CACHE_DIR = "1"
$env:TMP = $SetupTmpDir
$env:TEMP = $SetupTmpDir

# Clear any stale marker before starting/resuming installation
Remove-Item $ReadyMarker -Force -ErrorAction SilentlyContinue

try {
    $localPy = Find-RealPython311
    $uvExe = $null

    if (-not (Test-Path $VenvPy) -or -not (Test-Path $VenvPyw)) {
        if (Test-Path $VenvDir) {
            Write-Host "[1/3] 检测到上次未完成的残缺环境，正在清理重建 .coton-venv..." -ForegroundColor Yellow
            Remove-Item $VenvDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($localPy) {
            Write-Host "[1/3] 检测到本机 Python：$localPy，正在创建独立虚拟环境 .coton-venv..." -ForegroundColor Cyan
            & $localPy -m venv $VenvDir
            if ($LASTEXITCODE -ne 0) { throw "创建 .coton-venv 失败。" }
        } else {
            $uvExe = Ensure-UvBinary
            Write-Host "[1/3] 本机未检测到 Python 3.11+，正通过 uv 自动准备独立 Python 3.11 与 .coton-venv..." -ForegroundColor Cyan
            & $uvExe venv --python 3.11 $VenvDir --seed
            if ($LASTEXITCODE -ne 0) { throw "uv 创建 Python 3.11 虚拟环境失败。" }
        }
    } else {
        Write-Host "[1/3] 检测到上次中断的 .coton-venv，正在断点续装基础依赖..." -ForegroundColor Cyan
        if (-not $localPy) {
            $uvExe = Ensure-UvBinary
        }
    }

    Write-Host "[2/3] 正在安装核心基础依赖（首次约需 30-60 秒，请耐心等待）..." -ForegroundColor Cyan
    $coreDeps = @(
        "httpx>=0.27",
        "cryptography>=42",
        "pydantic>=2.7",
        "pydantic-settings>=2.3",
        "typer>=0.12",
        "rich>=13.7",
        "beautifulsoup4>=4.12",
        "pypdf>=6.18.1,<7",
        "reportlab>=4.0",
        "pypdfium2>=4.30",
        "mcp>=1.12,<2",
        "av>=11",
        "zhconv>=1.4",
        "opencv-python>=4.10",
        "openai>=1.40",
        "fastapi>=0.115",
        "uvicorn>=0.30"
    )

    if ($uvExe) {
        $argsList = @("pip", "install", "--no-cache", "--python", $VenvPy)
        if ($IndexUrl) { $argsList += @("--index-url", $IndexUrl) }
        $argsList += $coreDeps
        & $uvExe @argsList
    } else {
        $argsList = @("-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check")
        if ($IndexUrl) { $argsList += @("-i", $IndexUrl) }
        $argsList += $coreDeps
        & $VenvPy @argsList
    }
    if ($LASTEXITCODE -ne 0) {
        throw "基础依赖安装失败，请检查网络连接或切换其他网络源重试。"
    }

    # Clean up transient installer caches immediately after install
    Remove-Item $UvCacheDir -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item $PipCacheDir -Recurse -Force -ErrorAction SilentlyContinue

    # Write ASCII relative .pth so Chinese directory names always resolve cleanly on Windows
    $sitePkg = Join-Path $VenvDir "Lib\site-packages"
    [System.IO.File]::WriteAllText((Join-Path $sitePkg "pku_sync_root.pth"), "..\..\..`r`n", [System.Text.Encoding]::ASCII)

    # Self-check core imports before writing the completion marker
    Write-Host "[3/3] 正在校验运行环境完整性..." -ForegroundColor Cyan
    & $VenvPy -c "import pku_sync, fastapi, uvicorn, httpx, cv2, av, pypdf, pypdfium2, openai, zhconv; from pku_sync.panel.webapi import create_app"
    if ($LASTEXITCODE -ne 0) {
        throw "核心模块完整性校验未通过，请重新运行安装向导。"
    }

    # Mark installation complete ONLY after all dependencies and self-checks pass
    [System.IO.File]::WriteAllText($ReadyMarker, "ready`r`n", [System.Text.Encoding]::ASCII)

    Write-Host ""
    Write-Host "初始化完成！正在静默启动 Coton 工作台并打开浏览器..." -ForegroundColor Green
    $bgScript = Join-Path $Root "scripts\panel_bg.py"
    $startArgs = @($bgScript, "start")
    if ($NoOpen) { $startArgs += "--no-open" }
    & $VenvPyw @startArgs
    Start-Sleep -Seconds 2
} catch {
    Write-Host ""
    Write-Host "初始化遇到错误：$($_.Exception.Message)" -ForegroundColor Red
    Write-Host "提示：如果是网络问题，可重新双击并切换其他网络源，或直接下载 GitHub Releases 便携绿色包。" -ForegroundColor Yellow
    Read-Host "按回车键退出"
    exit 1
}

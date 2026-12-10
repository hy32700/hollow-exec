#Requires -Version 5.1
<#
.SYNOPSIS
    Initialize isolated HollowExec Python environment strictly on E: drive (zero C: bloat).
#>
[CmdletBinding()]
param(
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RuntimeDir = Join-Path $ProjectRoot "runtime"
$VenvDir = Join-Path $RuntimeDir "python-env"
$PipCache = Join-Path $RuntimeDir "cache\pip"
$HfCache = Join-Path $RuntimeDir "cache\hf"
$TmpDir = Join-Path $RuntimeDir "cache\tmp"
$PlaywrightDir = Join-Path $RuntimeDir "playwright"
$LlamaDir = Join-Path $RuntimeDir "llama-cpp"

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " HollowExec 环境初始化（零 C 盘膨胀模式）" -ForegroundColor Cyan
Write-Host " 项目目录: $ProjectRoot" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

# 1. Create required folders on E: drive
$dirs = @(
    $PipCache,
    $HfCache,
    $TmpDir,
    $PlaywrightDir,
    $LlamaDir,
    (Join-Path $ProjectRoot "models"),
    (Join-Path $ProjectRoot "workspace\dropoff"),
    (Join-Path $ProjectRoot "workspace\logs"),
    (Join-Path $ProjectRoot "workspace\outputs")
)
foreach ($d in $dirs) {
    if (-not (Test-Path $d)) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }
}

# 2. Enforce E: drive environment variables for caches and temp files
$env:PIP_CACHE_DIR = $PipCache
$env:HF_HOME = $HfCache
$env:PLAYWRIGHT_BROWSERS_PATH = $PlaywrightDir
$env:TEMP = $TmpDir
$env:TMP = $TmpDir
$env:PYTHONUTF8 = "1"

# 3. Locate standard Windows CPython (avoid MSYS2/MinGW python which breaks Windows wheels)
function Find-WindowsPython {
    param([string]$Preferred)
    if ($Preferred -and (Test-Path $Preferred)) {
        return $Preferred
    }

    # Check Windows Python Launcher (py -0p) first
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $lines = & py -0p 2>$null
        foreach ($line in $lines) {
            if ($line -match '([A-Za-z]:\\[^\r\n]+python\.exe)') {
                $candidate = $Matches[1].Trim()
                if ((Test-Path $candidate) -and ($candidate -notmatch 'msys64|mingw')) {
                    return $candidate
                }
            }
        }
    }

    # Fallback: search python/python3 on PATH excluding msys64/mingw
    foreach ($cmdName in @("python", "python3")) {
        $found = Get-Command $cmdName -All -ErrorAction SilentlyContinue
        foreach ($item in $found) {
            if ($item.Source -and ($item.Source -notmatch 'msys64|mingw|WindowsApps')) {
                return $item.Source
            }
        }
    }

    throw "未找到标准 Windows Python（请安装 Python 3.10+ 或使用 -PythonExe 指定路径）。"
}

$BasePython = Find-WindowsPython -Preferred $PythonExe
Write-Host "[1/4] 检测到 Windows Python: $BasePython" -ForegroundColor Green
& $BasePython --version

# 4. Create isolated virtualenv under runtime\python-env
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[2/4] 创建隔离虚拟环境: $VenvDir" -ForegroundColor Yellow
    & $BasePython -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) {
        throw "创建虚拟环境失败，退出码 $LASTEXITCODE"
    }
} else {
    Write-Host "[2/4] 复用已有虚拟环境: $VenvDir" -ForegroundColor Green
}

# 5. Install core requirements (and brick requirements if present) with pip cache on E:
Write-Host "[3/4] 安装核心依赖（PIP_CACHE_DIR=$PipCache）..." -ForegroundColor Yellow
& $VenvPython -m pip install --upgrade pip --cache-dir $PipCache
if ($LASTEXITCODE -ne 0) {
    throw "pip 升级失败，退出码 $LASTEXITCODE"
}

$CoreReq = Join-Path $ProjectRoot "requirements.txt"
if (Test-Path $CoreReq) {
    & $VenvPython -m pip install -r $CoreReq --cache-dir $PipCache
    if ($LASTEXITCODE -ne 0) {
        throw "安装 requirements.txt 失败，退出码 $LASTEXITCODE"
    }
}

$BricksReq = Join-Path $ProjectRoot "plugins\requirements-bricks.txt"
if (Test-Path $BricksReq) {
    Write-Host "[3.5/4] 检测到 plugins\requirements-bricks.txt，补充安装积木依赖..." -ForegroundColor Yellow
    & $VenvPython -m pip install -r $BricksReq --cache-dir $PipCache
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "部分可选积木依赖安装失败（退出码 $LASTEXITCODE），核心引擎仍可正常运行。"
    }
}

# 6. Verify core imports
Write-Host "[4/4] 校验核心模块导入..." -ForegroundColor Yellow
& $VenvPython -c "import fastapi, uvicorn, pydantic, httpx, yaml, pytest; print('HollowExec venv ready!')"
if ($LASTEXITCODE -ne 0) {
    throw "核心模块导入校验失败"
}

Write-Host ""
Write-Host "初始化完成！下一步：" -ForegroundColor Green
Write-Host "  1. 下载 CUDA 版 llama.cpp:  .\scripts\download_llama_cpp.ps1" -ForegroundColor White
Write-Host "  2. 启动本地工作台:           .\scripts\start.ps1" -ForegroundColor White

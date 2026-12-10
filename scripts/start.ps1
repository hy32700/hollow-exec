#Requires -Version 5.1
<#
.SYNOPSIS
    Launch HollowExec local FastAPI backend + Web Workbench (all caches strictly on E: drive).
#>
[CmdletBinding()]
param(
    [string]$HostAddr = "127.0.0.1",
    [int]$Port = 8765,
    [switch]$StartLlama,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
} catch {
    # Non-interactive host without console handle
}

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RuntimeDir = Join-Path $ProjectRoot "runtime"
$VenvPython = Join-Path $RuntimeDir "python-env\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Error "未找到隔离环境 $VenvPython 。请先运行 .\scripts\setup_env.ps1"
    exit 1
}

# Enforce E: drive paths for all caches and subprocesses
$env:PIP_CACHE_DIR = Join-Path $RuntimeDir "cache\pip"
$env:HF_HOME = Join-Path $RuntimeDir "cache\hf"
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $RuntimeDir "playwright"
$env:TEMP = Join-Path $RuntimeDir "cache\tmp"
$env:TMP = Join-Path $RuntimeDir "cache\tmp"
$env:PYTHONUTF8 = "1"

foreach ($d in @($env:PIP_CACHE_DIR, $env:HF_HOME, $env:PLAYWRIGHT_BROWSERS_PATH, $env:TEMP)) {
    if (-not (Test-Path $d)) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }
}

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " HollowExec · 空心执行器工作台启动中" -ForegroundColor Cyan
Write-Host " 地址: http://${HostAddr}:${Port}" -ForegroundColor Cyan
Write-Host " 运行目录: $ProjectRoot" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

# Optional: pre-start portable llama-server if requested and model exists
$LlamaProc = $null
$LlamaExe = Get-ChildItem -Path (Join-Path $RuntimeDir "llama-cpp") -Filter "llama-server.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
$ModelFile = Get-ChildItem -Path (Join-Path $ProjectRoot "models") -Filter "*.gguf" -ErrorAction SilentlyContinue | Where-Object { $_.Name -notmatch "lora" } | Select-Object -First 1
if (-not $ModelFile) {
    $FallbackBase = "E:\AI\models\Qwen3-8B-Q4_K_M.gguf"
    if (Test-Path $FallbackBase) {
        $ModelFile = Get-Item $FallbackBase
    }
}
$LoraFile = Get-ChildItem -Path (Join-Path $ProjectRoot "models") -Filter "*lora*.gguf" -ErrorAction SilentlyContinue | Select-Object -First 1

if ($StartLlama) {
    if ($LlamaExe -and $ModelFile) {
        $LlamaLog = Join-Path $ProjectRoot "workspace\logs\llama-server.log"
        Write-Host "[Llama] 启动便携版 llama-server: $($ModelFile.Name)" -ForegroundColor Green
        $QuotedModelPath = '"{0}"' -f $ModelFile.FullName
        $LlamaArgs = @(
            "--model", $QuotedModelPath,
            "--host", "127.0.0.1",
            "--port", "8080",
            "--ctx-size", "8192",
            "--n-gpu-layers", "99",
            "--parallel", "1",
            "--threads", "6",
            "--flash-attn", "on",
            "--cache-type-k", "q8_0",
            "--cache-type-v", "q8_0"
        )
        if ($LoraFile -and ($ModelFile.Name -notmatch "hollow-exec")) {
            Write-Host "[Llama] 叠加轻量 LoRA 适配器: $($LoraFile.Name)" -ForegroundColor Cyan
            $LlamaArgs += @("--lora", ('"{0}"' -f $LoraFile.FullName))
        }
        $LlamaProc = Start-Process -FilePath $LlamaExe.FullName -ArgumentList $LlamaArgs -WorkingDirectory $LlamaExe.DirectoryName -RedirectStandardOutput $LlamaLog -RedirectStandardError ($LlamaLog + ".err") -WindowStyle Hidden -PassThru
    } else {
        Write-Warning "未同时检测到 llama-server.exe 与可用 .gguf 权重，将以 Mock 演练就绪模式启动工作台。"
    }
} else {
    if ($ModelFile) {
        $loraTip = if ($LoraFile) { " + LoRA($($LoraFile.Name))" } else { "" }
        Write-Host "[提示] 已检测到本地权重: $($ModelFile.FullName)$loraTip（可在网页顶栏点击「启动」拉起 Qwen3-8B）" -ForegroundColor Green
    } else {
        Write-Host "[提示] 暂未检测到 .gguf 权重，工作台将以 Mock 演练就绪模式启动（放入 GGUF 后可在顶栏一键启动 8B）。" -ForegroundColor Yellow
    }
}

if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($BaseUrl)
        $healthUrl = "$BaseUrl/api/health"
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 500
            try {
                Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2 | Out-Null
                break
            } catch {
                # Wait for uvicorn to finish binding
            }
        }
        Start-Process $BaseUrl
    } -ArgumentList "http://${HostAddr}:${Port}" | Out-Null
}

Push-Location $ProjectRoot
try {
    & $VenvPython -m uvicorn core.server:app --host $HostAddr --port $Port
} finally {
    Pop-Location
    if ($LlamaProc -and (-not $LlamaProc.HasExited)) {
        Write-Host "[Llama] 正在停止 llama-server (PID=$($LlamaProc.Id))..." -ForegroundColor Yellow
        Stop-Process -Id $LlamaProc.Id -Force -ErrorAction SilentlyContinue
    }
}

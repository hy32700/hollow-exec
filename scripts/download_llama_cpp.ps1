#Requires -Version 5.1
<#
.SYNOPSIS
    Download portable Windows CUDA llama.cpp release into E:\local ai\hollow-exec\runtime\llama-cpp
    without touching C: drive or hitting GitHub REST API rate limits.
#>
[CmdletBinding()]
param(
    [string]$ReleaseTag = "",
    [ValidateSet("12.4", "13.5", "vulkan", "cpu")]
    [string]$Backend = "12.4",
    [switch]$Force
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$RuntimeDir = Join-Path $ProjectRoot "runtime"
$TargetDir = Join-Path $RuntimeDir "llama-cpp"
$TmpDir = Join-Path $RuntimeDir "cache\tmp"

New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null

# Keep all temp operations strictly off C: drive
$env:TEMP = $TmpDir
$env:TMP = $TmpDir

$ExistingServer = Join-Path $TargetDir "llama-server.exe"
$NeedsCudart = $Backend -in @("12.4", "13.5")
$HasCudart = $true
if ($NeedsCudart) {
    $cudartDll = Get-ChildItem -Path $TargetDir -Filter "cudart64_*.dll" -ErrorAction SilentlyContinue | Select-Object -First 1
    $cublasDll = Get-ChildItem -Path $TargetDir -Filter "cublas64_*.dll" -ErrorAction SilentlyContinue | Select-Object -First 1
    $HasCudart = [bool]($cudartDll -and $cublasDll)
}

if ((Test-Path $ExistingServer) -and $HasCudart -and (-not $Force)) {
    Write-Host "已存在完整便携版 llama-server.exe（含所需运行库）: $ExistingServer（如需重装请加 -Force）" -ForegroundColor Green
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $ExistingServer --version 2>&1 | ForEach-Object { Write-Host "$_" }
    & $ExistingServer --list-devices 2>&1 | ForEach-Object { Write-Host "$_" }
    $ErrorActionPreference = $prevEap
    exit 0
} elseif ((Test-Path $ExistingServer) -and (-not $HasCudart) -and (-not $Force)) {
    Write-Warning "检测到 llama-server.exe 已存在，但缺少 CUDA 运行库 DLL（cudart64_*.dll / cublas64_*.dll），将自动补全下载..."
}

Write-Host "========================================" -ForegroundColor Cyan
Write-Host " HollowExec · 下载便携版 llama.cpp (Windows x64)" -ForegroundColor Cyan
Write-Host " 目标目录: $TargetDir" -ForegroundColor Cyan
Write-Host " 加速后端: $Backend" -ForegroundColor Cyan
Write-Host "========================================" -ForegroundColor Cyan

# 1. Discover latest binary release tag (b<digits>) via HTML page (avoids GitHub API 403 rate limit)
if (-not $ReleaseTag) {
    Write-Host "[1/4] 正在获取 ggml-org/llama.cpp 最新二进制版本..." -ForegroundColor Yellow
    $relHtml = & curl.exe -fsSL "https://github.com/ggml-org/llama.cpp/releases"
    if ($LASTEXITCODE -ne 0) {
        throw "无法访问 GitHub Releases 页面，请检查网络连接或传入 -ReleaseTag 参数。"
    }
    $tagMatch = [regex]::Match($relHtml, '/ggml-org/llama\.cpp/releases/tag/(b\d+)')
    if (-not $tagMatch.Success) {
        throw "未能在 Releases 页面解析到 bXXXX 版本号。"
    }
    $ReleaseTag = $tagMatch.Groups[1].Value
}
Write-Host "锁定版本: $ReleaseTag" -ForegroundColor Green

# 2. Fetch expanded asset list for the tag
Write-Host "[2/4] 正在匹配 Windows x64 ($Backend) 压缩包..." -ForegroundColor Yellow
$assetsHtml = & curl.exe -fsSL "https://github.com/ggml-org/llama.cpp/releases/expanded_assets/$ReleaseTag"
if ($LASTEXITCODE -ne 0) {
    throw "获取 $ReleaseTag 资产列表失败。"
}
$allHrefs = [regex]::Matches($assetsHtml, 'href="(/ggml-org/llama\.cpp/releases/download/[^"]+\.zip)"') |
    ForEach-Object { $_.Groups[1].Value } |
    Sort-Object -Unique

$mainPattern = switch ($Backend) {
    "12.4"   { "llama-$ReleaseTag-bin-win-cuda-12\.4-x64\.zip$" }
    "13.5"   { "llama-$ReleaseTag-bin-win-cuda-13\.5-x64\.zip$" }
    "vulkan" { "llama-$ReleaseTag-bin-win-vulkan-x64\.zip$" }
    "cpu"    { "llama-$ReleaseTag-bin-win-cpu-x64\.zip$" }
}
$cudartPattern = switch ($Backend) {
    "12.4"   { "cudart-llama-bin-win-cuda-12\.4-x64\.zip$" }
    "13.5"   { "cudart-llama-bin-win-cuda-13\.5-x64\.zip$" }
    default  { "" }
}

$mainRelUrl = $allHrefs | Where-Object { $_ -match $mainPattern } | Select-Object -First 1
if (-not $mainRelUrl) {
    # Fallback: match any win-cuda-12* x64 zip if exact version shifted
    if ($Backend -in @("12.4", "13.5")) {
        $mainRelUrl = $allHrefs | Where-Object { $_ -match "llama-$ReleaseTag-bin-win-cuda-12\.\d+-x64\.zip$" } | Select-Object -First 1
    }
}
if (-not $mainRelUrl) {
    throw "在版本 $ReleaseTag 中未找到匹配 '$mainPattern' 的 Windows x64 安装包。"
}

$downloads = @()
if ((-not (Test-Path $ExistingServer)) -or $Force) {
    $downloads += "https://github.com$mainRelUrl"
}
if ($cudartPattern -and ((-not $HasCudart) -or $Force)) {
    $cudartRelUrl = $allHrefs | Where-Object { $_ -match $cudartPattern } | Select-Object -First 1
    if ($cudartRelUrl) {
        $downloads += "https://github.com$cudartRelUrl"
    }
}

# 3. Download & extract strictly inside E:\local ai\hollow-exec\runtime\
Write-Host "[3/4] 正在下载并解压至 E: 盘隔离目录..." -ForegroundColor Yellow
foreach ($url in $downloads) {
    $fileName = Split-Path -Leaf $url
    $zipPath = Join-Path $TmpDir $fileName
    Write-Host "  -> 下载 $fileName ..." -ForegroundColor Cyan
    & curl.exe -fL --retry 3 --retry-delay 2 -o $zipPath $url
    if ($LASTEXITCODE -ne 0) {
        throw "下载失败: $url"
    }
    Write-Host "  -> 解压 $fileName 到 $TargetDir ..." -ForegroundColor Cyan
    & tar.exe -xf $zipPath -C $TargetDir
    if ($LASTEXITCODE -ne 0) {
        throw "解压失败: $zipPath"
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $zipPath
}

# 4. Verify llama-server.exe
Write-Host "[4/4] 校验便携版 llama-server.exe..." -ForegroundColor Yellow
$serverExe = Get-ChildItem -Path $TargetDir -Filter "llama-server.exe" -Recurse | Select-Object -First 1
if (-not $serverExe) {
    throw "解压完成但未找到 llama-server.exe，请检查 $TargetDir。"
}

if ($NeedsCudart) {
    $cudartCheck = Get-ChildItem -Path $TargetDir -Filter "cudart64_*.dll" -ErrorAction SilentlyContinue | Select-Object -First 1
    $cublasCheck = Get-ChildItem -Path $TargetDir -Filter "cublas64_*.dll" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not ($cudartCheck -and $cublasCheck)) {
        throw "CUDA 运行库校验失败：未在 $TargetDir 找到 cudart64_*.dll 与 cublas64_*.dll。"
    }
}

Write-Host "便携版 llama.cpp ($ReleaseTag) 安装成功: $($serverExe.FullName)" -ForegroundColor Green
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& $serverExe.FullName --version 2>&1 | ForEach-Object { Write-Host "$_" }
& $serverExe.FullName --list-devices 2>&1 | ForEach-Object { Write-Host "$_" }
$ErrorActionPreference = $prevEap

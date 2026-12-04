# GicaAIChat 服务安装脚本 (NSSM) —— 兼容 PowerShell 3.0（Windows Server 2012）
# 用法（管理员 PowerShell）：
#   .\install-service.ps1 -NssmPath "E:\nssm\nssm.exe"
param(
    [string]$ServiceName = "GicaAIChat",
    [string]$ProjectRoot = "E:\py_project\ai-chatbox",
    [string]$NssmPath    = "nssm"
)

$ErrorActionPreference = "Stop"

function Assert-Exists($path, $label) {
    if (-not (Test-Path -LiteralPath $path)) {
        throw "$label 不存在：$path"
    }
}

# 解析 nssm.exe 的绝对路径：优先当文件路径，其次当命令名查 PATH
function Resolve-Nssm([string]$candidate) {
    if (Test-Path -LiteralPath $candidate) {
        return (Resolve-Path -LiteralPath $candidate).Path
    }
    $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
    if ($cmd) {
        if ($cmd.Source) { return [string]$cmd.Source }
        if ($cmd.Path)   { return [string]$cmd.Path }
    }
    return $null
}

# 统一调用 nssm，避免 & $var 的跨版本解析问题
function Invoke-Nssm {
    param(
        [Parameter(ValueFromRemainingArguments = $true)]
        [string[]]$Rest
    )
    & $script:NssmExe @Rest 2>&1 | Out-Null
    return $LASTEXITCODE
}

# 1. 前置检查
Assert-Exists $ProjectRoot           "项目目录"
Assert-Exists "$ProjectRoot\main.py" "main.py"
Assert-Exists "$ProjectRoot\.env"    ".env（没有它服务起不来）"
$python = "$ProjectRoot\.venv\Scripts\python.exe"
Assert-Exists $python                "虚拟环境 python.exe"

$script:NssmExe = Resolve-Nssm $NssmPath
if (-not $script:NssmExe) {
    throw "找不到 nssm.exe。请确认路径：$NssmPath ，或用 Get-ChildItem E:\nssm -Recurse -Filter nssm.exe 找实际位置。"
}
Write-Host ("nssm 路径: " + $script:NssmExe)

$logDir = "$ProjectRoot\logs"
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

# 2. 若服务已存在，先停掉再删（重新安装）
$existing = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($existing) {
    Write-Host "服务 $ServiceName 已存在，先停止并删除..."
    Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    Invoke-Nssm remove $ServiceName confirm | Out-Null
}

# 3. 安装服务
Write-Host "安装服务 $ServiceName ..."
$rc = Invoke-Nssm install $ServiceName $python "main.py"
if ($rc -ne 0) { throw "nssm install 失败，退出码 $rc" }

# 4. 关键配置
Invoke-Nssm set $ServiceName AppDirectory $ProjectRoot                      | Out-Null  # cwd 必须是项目根目录
Invoke-Nssm set $ServiceName DisplayName  "Gica AI Chat"                    | Out-Null
Invoke-Nssm set $ServiceName Description  "AI Chatbox (FastAPI + uvicorn)"  | Out-Null
Invoke-Nssm set $ServiceName Start        SERVICE_AUTO_START                | Out-Null  # 开机自启
Invoke-Nssm set $ServiceName AppExit      Default Restart                    | Out-Null  # 崩溃自动重启
Invoke-Nssm set $ServiceName AppRestartDelay 3000                           | Out-Null  # 重启间隔 3 秒

# 环境变量：日志实时刷新；.env 已由工作目录加载
Invoke-Nssm set $ServiceName AppEnvironmentExtra "PYTHONUNBUFFERED=1"       | Out-Null

# 日志（按 10MB 轮转）
Invoke-Nssm set $ServiceName AppStdout       "$logDir\service-stdout.log"   | Out-Null
Invoke-Nssm set $ServiceName AppStderr       "$logDir\service-stderr.log"   | Out-Null
Invoke-Nssm set $ServiceName AppRotateFiles  1                               | Out-Null
Invoke-Nssm set $ServiceName AppRotateOnline 1                               | Out-Null
Invoke-Nssm set $ServiceName AppRotateBytes  10485760                        | Out-Null

# 5. 启动
Write-Host "启动服务 ..."
Start-Service -Name $ServiceName
Start-Sleep -Seconds 3

# 6. 验证
$svc = Get-Service -Name $ServiceName
Write-Host ""
Write-Host ("服务状态：" + $svc.Status)
Write-Host "日志文件：$logDir\service-stdout.log / service-stderr.log"
Write-Host "健康检查：http://127.0.0.1:5088/health"
Write-Host ""
Write-Host "常用命令："
Write-Host "  查看状态 : Get-Service $ServiceName"
Write-Host "  停止     : Stop-Service  $ServiceName"
Write-Host "  启动     : Start-Service $ServiceName"
Write-Host "  重启     : Restart-Service $ServiceName"
Write-Host "  卸载     : & '$script:NssmExe' stop $ServiceName; & '$script:NssmExe' remove $ServiceName confirm"

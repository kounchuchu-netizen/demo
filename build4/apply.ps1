#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$InstallDirectory,
    [string]$UserDataDirectory,
    [string]$ModelPath,
    [switch]$RealInstallation
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'patch_common.psm1') -Force -DisableNameChecking

$manifest = Read-JsonFile (Join-Path $PSScriptRoot 'manifest.json')
$context = Resolve-PatchContext -InstallDirectory $InstallDirectory -UserDataDirectory $UserDataDirectory -RealInstallation:$RealInstallation

if ($context.IsRealInstallation -and -not (Test-IsAdministrator)) {
    Write-Host '替换活动安装目录的服务端需要管理员权限，将打开 UAC 确认。'
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"{0}"' -f $PSCommandPath))
    if ($PSBoundParameters.ContainsKey('InstallDirectory')) {
        $arguments += @('-InstallDirectory', ('"{0}"' -f $InstallDirectory), '-UserDataDirectory', ('"{0}"' -f $UserDataDirectory), '-RealInstallation')
    }
    if ($PSBoundParameters.ContainsKey('ModelPath')) { $arguments += @('-ModelPath', ('"{0}"' -f $ModelPath)) }
    $elevated = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $arguments -Wait -PassThru
    exit $elevated.ExitCode
}

$patchServer = Join-Path $PSScriptRoot 'zhiyi-server.exe'
if (-not [System.IO.File]::Exists($patchServer)) { throw '补丁包缺少 zhiyi-server.exe。' }
if (-not (Test-Version174 $patchServer)) { throw '补丁服务端文件版本不是 1.7.4。' }
$patchHash = Get-Sha256 $patchServer
if ($patchHash -cne ([string]$manifest.patch_server_sha256).ToLowerInvariant()) { throw '补丁服务端哈希与 manifest.json 不一致。' }

if ([string]::IsNullOrWhiteSpace($ModelPath)) {
    $candidate = Get-FullPath (Join-Path $PSScriptRoot '..\..\novel_gram_stage3\deliverable\guyan_ngram_stage3\models\guyan_16books.ngram')
    if ([System.IO.File]::Exists($candidate)) { $ModelPath = $candidate }
}
if ([string]::IsNullOrWhiteSpace($ModelPath) -or -not [System.IO.File]::Exists($ModelPath)) {
    throw '找不到第三阶段古言模型，请用 -ModelPath 显式指定 guyan_16books.ngram。'
}
$ModelPath = Get-FullPath $ModelPath
$modelHash = Get-Sha256 $ModelPath
if ($modelHash -cne ([string]$manifest.model_sha256).ToLowerInvariant()) { throw '古言模型 SHA-256 不符合第三阶段交付，拒绝应用。' }

[void][System.IO.Directory]::CreateDirectory($context.PatchDataDirectory)
$lockPath = Join-Path $context.PatchDataDirectory '.patch.lock'
$lock = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::OpenOrCreate,
                               [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
$wasRunning = $false
try {
    Write-PatchLog $context.PatchDataDirectory 'apply.log' "开始检查；隔离测试=$($context.IsIsolatedTest)"
    $statePath = Join-Path $context.PatchDataDirectory 'state.json'
    $existingState = $null
    if ([System.IO.File]::Exists($statePath)) { $existingState = Read-JsonFile $statePath }
    $backupDirectory = Join-Path $context.PatchDataDirectory 'backup'
    $backupServer = Join-Path $backupDirectory 'zhiyi-server-1.7.4.original.exe'
    $configBackup = Join-Path $backupDirectory 'data-default-before.json'
    $currentHash = Get-Sha256 $context.ServerPath
    $alreadyPatched = $currentHash -ceq $patchHash

    if ($alreadyPatched -and $null -eq $existingState) {
        throw '目标已经是本补丁服务端，但缺少状态文件。为避免把补丁文件误备份成原版，已中止。'
    }
    if (-not $alreadyPatched -and $null -ne $existingState) {
        $knownOriginal = ([string]$existingState.original_server_sha256).ToLowerInvariant()
        if ($currentHash -cne $knownOriginal) {
            throw '目标服务端既不是本补丁，也不是备份记录的原版；可能已由官方更新或手动替换，拒绝覆盖。'
        }
    }

    if ([System.IO.File]::Exists($context.ModelDestination)) {
        if ((Get-Sha256 $context.ModelDestination) -cne $modelHash) {
            throw "用户数据目录已有不同的古言模型，未覆盖：$($context.ModelDestination)"
        }
    } else {
        Copy-AtomicFile $ModelPath $context.ModelDestination
    }
    if ((Get-Sha256 $context.ModelDestination) -cne $modelHash) { throw '模型复制后的哈希校验失败。' }

    $configDocument = Read-ConfigDocument $context.ConfigPath
    $originalConfigExisted = $configDocument.Existed
    $originalConfigBytes = [byte[]]@()
    if ($originalConfigExisted) {
        $originalConfigBytes = [System.IO.File]::ReadAllBytes($context.ConfigPath)
    }
    $configCorrect = Test-PatchConfigValues $configDocument.Document $context.ModelDestination
    if ($alreadyPatched -and $configCorrect) {
        Write-PatchLog $context.PatchDataDirectory 'apply.log' '服务端、模型和配置均已应用；幂等检查未创建新备份。'
        [pscustomobject]@{ status = 'already_applied'; server = $context.ServerPath; config = $context.ConfigPath; model = $context.ModelDestination } | ConvertTo-Json -Compress
        return
    }

    $originalServerHash = ''
    if ($alreadyPatched) {
        $originalServerHash = ([string]$existingState.original_server_sha256).ToLowerInvariant()
        $configState = $existingState.config
    } else {
        $originalServerHash = $currentHash
        if ([System.IO.File]::Exists($backupServer)) {
            if ((Get-Sha256 $backupServer) -cne $originalServerHash) {
                throw '已有原版服务端备份与当前目标不一致，拒绝覆盖备份。'
            }
        } else {
            Copy-AtomicFile $context.ServerPath $backupServer
        }
        $configState = Get-PatchConfigState $configDocument.Document
        Write-AtomicBytes $configBackup $originalConfigBytes
    }

    $serverWriteAttempted = $false
    $configWriteAttempted = $false
    try {
        if ($context.IsRealInstallation) { $wasRunning = Stop-TargetServer $context }
        if (-not $alreadyPatched) {
            $serverWriteAttempted = $true
            Copy-AtomicFile $patchServer $context.ServerPath
        }
        Set-PatchConfigValues $configDocument.Document $context.ModelDestination
        $configJson = ($configDocument.Document | ConvertTo-Json -Depth 100) + "`n"
        $configWriteAttempted = $true
        Write-AtomicText $context.ConfigPath $configJson
        $configChanged = $true

        if ((Get-Sha256 $context.ServerPath) -cne $patchHash) { throw '服务端替换后的哈希校验失败。' }
        $verifiedConfig = (Read-ConfigDocument $context.ConfigPath).Document
        if (-not (Test-PatchConfigValues $verifiedConfig $context.ModelDestination)) { throw '配置写入后的字段校验失败。' }

        $state = [pscustomobject]@{
            format = 1
            status = 'applied'
            target_version = '1.7.4'
            install_directory = $context.InstallDirectory
            original_server_sha256 = $originalServerHash
            patched_server_sha256 = $patchHash
            original_server_backup = $backupServer
            config_backup = $configBackup
            model_path = $context.ModelDestination
            model_sha256 = $modelHash
            original_config_existed = $originalConfigExisted
            original_config_sha256 = (Get-Sha256 $configBackup)
            patched_config_sha256 = (Get-Sha256 $context.ConfigPath)
            config = $configState
        }
        Write-AtomicText $statePath (($state | ConvertTo-Json -Depth 20) + "`n")
        Write-PatchLog $context.PatchDataDirectory 'apply.log' "应用成功；服务端已替换=$(-not $alreadyPatched)"
    } catch {
        $operationError = $_
        if ($serverWriteAttempted) {
            try { Copy-AtomicFile $backupServer $context.ServerPath } catch { Write-Warning "服务端自动恢复失败：$($_.Exception.Message)" }
        }
        if ($configWriteAttempted) {
            try {
                if ($originalConfigExisted) {
                    Write-AtomicBytes $context.ConfigPath $originalConfigBytes
                } elseif ([System.IO.File]::Exists($context.ConfigPath)) {
                    [System.IO.File]::Delete($context.ConfigPath)
                }
            } catch { Write-Warning "配置自动恢复失败：$($_.Exception.Message)" }
        }
        Write-PatchLog $context.PatchDataDirectory 'apply.log' "应用失败并尝试恢复：$($operationError.Exception.Message)"
        throw $operationError
    } finally {
        if ($context.IsRealInstallation) { Start-TargetServer $context $wasRunning }
    }

    [pscustomobject]@{ status = 'applied'; server = $context.ServerPath; config = $context.ConfigPath; model = $context.ModelDestination } | ConvertTo-Json -Compress
} finally {
    $lock.Dispose()
}

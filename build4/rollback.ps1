#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$InstallDirectory,
    [string]$UserDataDirectory,
    [switch]$RealInstallation
)
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'patch_common.psm1') -Force -DisableNameChecking

$manifest = Read-JsonFile (Join-Path $PSScriptRoot 'manifest.json')
$context = Resolve-PatchContext -InstallDirectory $InstallDirectory -UserDataDirectory $UserDataDirectory -RealInstallation:$RealInstallation -AllowOtherVersion

if ($context.IsRealInstallation -and -not (Test-IsAdministrator)) {
    Write-Host '恢复活动安装目录的服务端和基础配置可能需要管理员权限，将打开 UAC 确认。'
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"{0}"' -f $PSCommandPath))
    if ($PSBoundParameters.ContainsKey('InstallDirectory')) {
        $arguments += @('-InstallDirectory', ('"{0}"' -f $InstallDirectory), '-UserDataDirectory', ('"{0}"' -f $UserDataDirectory), '-RealInstallation')
    }
    $elevated = Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList $arguments -Wait -PassThru
    exit $elevated.ExitCode
}

[void][System.IO.Directory]::CreateDirectory($context.PatchDataDirectory)
$lockPath = Join-Path $context.PatchDataDirectory '.patch.lock'
$lock = [System.IO.File]::Open($lockPath, [System.IO.FileMode]::OpenOrCreate,
                               [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
$wasRunning = $false
try {
    $statePath = Join-Path $context.PatchDataDirectory 'state.json'
    if (-not [System.IO.File]::Exists($statePath)) {
        throw '缺少补丁状态文件，无法安全判断原版备份和基础配置原值；未修改任何文件。'
    }
    $state = Read-JsonFile $statePath
    if ([int]$state.format -ne 1 -or [string]$state.target_version -cne '1.7.4') {
        throw '补丁状态文件格式或目标版本不受支持。'
    }
    $originalHash = ([string]$state.original_server_sha256).ToLowerInvariant()
    $patchedHash = ([string]$state.patched_server_sha256).ToLowerInvariant()
    $manifestPatchHash = ([string]$manifest.patch_server_sha256).ToLowerInvariant()
    if ($patchedHash -cne $manifestPatchHash) {
        throw '状态文件记录的补丁哈希与当前 manifest.json 不一致，拒绝操作。'
    }
    $backupDirectory = Join-Path $context.PatchDataDirectory 'backup'
    $backupServer = Join-Path $backupDirectory 'zhiyi-server-1.7.4.original.exe'
    $configBackup = Join-Path $backupDirectory 'data-default-before.json'
    if (-not [System.IO.File]::Exists($backupServer)) { throw '缺少原版服务端备份，未修改任何文件。' }
    if ((Get-Sha256 $backupServer) -cne $originalHash) { throw '原版服务端备份哈希不符，拒绝恢复。' }
    if (-not (Test-Version174 $backupServer)) { throw '原版服务端备份的文件版本不是 1.7.4，拒绝恢复。' }
    if (-not [System.IO.File]::Exists($configBackup)) { throw '缺少原基础配置备份，未修改任何文件。' }
    $originalConfigHash = Get-Sha256 $configBackup
    $originalConfigHashProperty = $state.PSObject.Properties['original_config_sha256']
    if ($null -ne $originalConfigHashProperty -and
        ([string]$originalConfigHashProperty.Value).ToLowerInvariant() -cne $originalConfigHash) {
        throw '基础配置备份哈希与状态文件不符，拒绝恢复。'
    }
    $originalConfigExisted = $true
    $originalConfigExistedProperty = $state.PSObject.Properties['original_config_existed']
    if ($null -ne $originalConfigExistedProperty) {
        $originalConfigExisted = [bool]$originalConfigExistedProperty.Value
    }

    Write-PatchLog $context.PatchDataDirectory 'rollback.log' "开始回滚；隔离测试=$($context.IsIsolatedTest)"
    $currentHash = Get-Sha256 $context.ServerPath
    $serverAction = ''
    $configAction = ''
    $serverWriteAttempted = $false
    $configWriteAttempted = $false
    $currentConfigExisted = [System.IO.File]::Exists($context.ConfigPath)
    $currentConfigBytes = [byte[]]@()
    if ($currentConfigExisted) { $currentConfigBytes = [System.IO.File]::ReadAllBytes($context.ConfigPath) }
    try {
        if ($currentHash -ceq $patchedHash) {
            if (-not (Test-Version174 $context.ServerPath)) {
                throw '当前文件哈希虽等于补丁，但文件版本不是 1.7.4，拒绝恢复。'
            }
            if ($context.IsRealInstallation) { $wasRunning = Stop-TargetServer $context }
            $serverWriteAttempted = $true
            Copy-AtomicFile $backupServer $context.ServerPath
            if ((Get-Sha256 $context.ServerPath) -cne $originalHash) { throw '原版服务端恢复后的哈希校验失败。' }
            $serverAction = 'restored_original'
        } elseif ($currentHash -ceq $originalHash) {
            $serverAction = 'already_original'
        } else {
            $serverAction = 'skipped_unknown_or_upgraded_server'
            $configAction = 'skipped_unknown_or_upgraded_server'
            Write-Warning '当前服务端既不是本补丁，也不是备份记录的原版；可能已升级或被手动替换。不会覆盖该 EXE，也不会把旧基础配置写入该目录。'
        }

        if ($serverAction -ne 'skipped_unknown_or_upgraded_server') {
            if ($context.IsRealInstallation -and $serverAction -eq 'already_original') {
                $wasRunning = Stop-TargetServer $context
            }
            if ($originalConfigExisted) {
                if (-not $currentConfigExisted -or (Get-Sha256 $context.ConfigPath) -cne $originalConfigHash) {
                    $configWriteAttempted = $true
                    Write-AtomicBytes $context.ConfigPath ([System.IO.File]::ReadAllBytes($configBackup))
                    $configAction = 'restored_original_base_config'
                } else {
                    $configAction = 'already_original_base_config'
                }
                if ((Get-Sha256 $context.ConfigPath) -cne $originalConfigHash) {
                    throw '基础配置恢复后的 SHA-256 校验失败。'
                }
            } else {
                if ($currentConfigExisted) {
                    $configWriteAttempted = $true
                    [System.IO.File]::Delete($context.ConfigPath)
                    $configAction = 'removed_base_config_created_by_patch'
                } else {
                    $configAction = 'already_absent_base_config'
                }
                if ([System.IO.File]::Exists($context.ConfigPath)) { throw '删除补丁新建基础配置失败。' }
            }
        }

        $newStatus = if ($serverAction -eq 'skipped_unknown_or_upgraded_server') {
            'server_and_base_config_left_untouched'
        } else {
            'rolled_back'
        }
        $state | Add-Member -MemberType NoteProperty -Name 'status' -Value $newStatus -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_server_action' -Value $serverAction -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_config_action' -Value $configAction -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_server_sha256' -Value (Get-Sha256 $context.ServerPath) -Force
        $finalConfigHash = ''
        if ([System.IO.File]::Exists($context.ConfigPath)) { $finalConfigHash = Get-Sha256 $context.ConfigPath }
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_config_sha256' -Value $finalConfigHash -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_at' -Value ([datetime]::Now.ToString('o')) -Force
        Write-AtomicText $statePath (($state | ConvertTo-Json -Depth 30) + "`n")
        Write-PatchLog $context.PatchDataDirectory 'rollback.log' "回滚完成；服务端=$serverAction；基础配置=$configAction"

        [pscustomobject]@{
            status = $newStatus
            server_action = $serverAction
            config_action = $configAction
            server = $context.ServerPath
            base_config = $context.ConfigPath
            user_config_untouched = $true
            backups_and_model_retained = $true
        } | ConvertTo-Json -Compress
    } catch {
        $operationError = $_
        if ($configWriteAttempted) {
            try {
                if ($currentConfigExisted) {
                    Write-AtomicBytes $context.ConfigPath $currentConfigBytes
                } elseif ([System.IO.File]::Exists($context.ConfigPath)) {
                    [System.IO.File]::Delete($context.ConfigPath)
                }
            } catch { Write-Warning "基础配置自动恢复失败：$($_.Exception.Message)" }
        }
        if ($serverWriteAttempted -and $currentHash -ceq $patchedHash) {
            try {
                $patchServer = Join-Path $PSScriptRoot 'zhiyi-server.exe'
                if ((Get-Sha256 $context.ServerPath) -cne $patchedHash) {
                    Copy-AtomicFile $patchServer $context.ServerPath
                }
            } catch { Write-Warning "服务端回滚失败后恢复原状态失败：$($_.Exception.Message)" }
        }
        Write-PatchLog $context.PatchDataDirectory 'rollback.log' "回滚失败并尝试恢复操作前状态：$($operationError.Exception.Message)"
        throw $operationError
    } finally {
        if ($context.IsRealInstallation) { Start-TargetServer $context $wasRunning }
    }
} finally {
    $lock.Dispose()
}

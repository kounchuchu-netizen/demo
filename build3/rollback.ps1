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
    Write-Host '恢复活动安装目录的服务端可能需要管理员权限，将打开 UAC 确认。'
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
        throw '缺少补丁状态文件，无法安全判断原版备份和配置原值；未修改任何文件。'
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
    $backupServer = Join-Path (Join-Path $context.PatchDataDirectory 'backup') 'zhiyi-server-1.7.4.original.exe'
    if (-not [System.IO.File]::Exists($backupServer)) { throw '缺少原版服务端备份，未修改任何文件。' }
    if ((Get-Sha256 $backupServer) -cne $originalHash) { throw '原版服务端备份哈希不符，拒绝恢复。' }
    if (-not (Test-Version174 $backupServer)) { throw '原版服务端备份的文件版本不是 1.7.4，拒绝恢复。' }

    Write-PatchLog $context.PatchDataDirectory 'rollback.log' "开始回滚；隔离测试=$($context.IsIsolatedTest)"
    $currentHash = Get-Sha256 $context.ServerPath
    $serverAction = ''
    $serverWriteAttempted = $false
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
            Write-Warning '当前服务端既不是本补丁，也不是备份记录的原版；可能已升级或被手动替换。不会覆盖该 EXE，只清理仍等于补丁值的配置字段。'
        }

        $configAction = 'no_config_file'
        $configWriteAttempted = $false
        $originalConfigBytes = [byte[]]@()
        $configExisted = [System.IO.File]::Exists($context.ConfigPath)
        if ($configExisted) {
            $originalConfigBytes = [System.IO.File]::ReadAllBytes($context.ConfigPath)
            $configDocument = Read-ConfigDocument $context.ConfigPath
            $beforeJson = $configDocument.Document | ConvertTo-Json -Depth 100 -Compress
            Restore-PatchConfigValues $configDocument.Document $state.config ([string]$state.model_path)
            $afterJson = $configDocument.Document | ConvertTo-Json -Depth 100 -Compress
            if ($afterJson -cne $beforeJson) {
                try {
                    $configWriteAttempted = $true
                    $originalConfigExistedProperty = $state.PSObject.Properties['original_config_existed']
                    $originallyAbsent = $null -ne $originalConfigExistedProperty -and
                                        -not [bool]$originalConfigExistedProperty.Value
                    if ($originallyAbsent -and @($configDocument.Document.PSObject.Properties).Count -eq 0) {
                        [System.IO.File]::Delete($context.ConfigPath)
                        $configAction = 'removed_config_created_by_patch'
                    } else {
                        Write-AtomicText $context.ConfigPath ($afterJson + "`n")
                        $configAction = 'restored_patch_fields_preserved_other_changes'
                    }
                } catch {
                    try { Write-AtomicBytes $context.ConfigPath $originalConfigBytes } catch {
                        Write-Warning "配置自动恢复失败：$($_.Exception.Message)"
                    }
                    throw
                }
            } else {
                $configAction = 'no_applicable_patch_values_or_user_changed_fields'
            }
        }

        $newStatus = if ($serverAction -eq 'skipped_unknown_or_upgraded_server') {
            'config_reviewed_server_left_untouched'
        } else {
            'rolled_back'
        }
        $state | Add-Member -MemberType NoteProperty -Name 'status' -Value $newStatus -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_server_action' -Value $serverAction -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_config_action' -Value $configAction -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_server_sha256' -Value (Get-Sha256 $context.ServerPath) -Force
        $state | Add-Member -MemberType NoteProperty -Name 'last_rollback_at' -Value ([datetime]::Now.ToString('o')) -Force
        Write-AtomicText $statePath (($state | ConvertTo-Json -Depth 30) + "`n")
        Write-PatchLog $context.PatchDataDirectory 'rollback.log' "回滚完成；服务端=$serverAction；配置=$configAction"

        [pscustomobject]@{
            status = $newStatus
            server_action = $serverAction
            config_action = $configAction
            server = $context.ServerPath
            config = $context.ConfigPath
            backups_and_model_retained = $true
        } | ConvertTo-Json -Compress
    } catch {
        $operationError = $_
        if ($serverWriteAttempted -and $currentHash -ceq $patchedHash) {
            $restoredHash = Get-Sha256 $context.ServerPath
            if ($restoredHash -cne $originalHash -and $restoredHash -cne $patchedHash) {
                Write-Warning '服务端当前不是可识别的原版或补丁版本，请保留备份并手工检查。'
            }
        }
        Write-PatchLog $context.PatchDataDirectory 'rollback.log' "回滚失败：$($operationError.Exception.Message)"
        throw $operationError
    } finally {
        if ($context.IsRealInstallation) { Start-TargetServer $context $wasRunning }
    }
} finally {
    $lock.Dispose()
}

#requires -Version 5.1
Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

function Get-FullPath {
    param([Parameter(Mandatory)][string]$Path)
    return [System.IO.Path]::GetFullPath($Path)
}

function Get-Sha256 {
    param([Parameter(Mandatory)][string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Read-JsonFile {
    param([Parameter(Mandatory)][string]$Path)
    $text = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    return ($text | ConvertFrom-Json)
}

function Write-AtomicText {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][AllowEmptyString()][string]$Text
    )
    $directory = Split-Path -Parent $Path
    [void][System.IO.Directory]::CreateDirectory($directory)
    $temporary = Join-Path $directory ('.' + [System.IO.Path]::GetFileName($Path) + '.' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [System.IO.File]::WriteAllText($temporary, $Text, [System.Text.UTF8Encoding]::new($false))
        if ([System.IO.File]::Exists($Path)) {
            [System.IO.File]::Replace($temporary, $Path, [NullString]::Value)
        } else {
            [System.IO.File]::Move($temporary, $Path)
        }
    } finally {
        if ([System.IO.File]::Exists($temporary)) { [System.IO.File]::Delete($temporary) }
    }
}

function Write-AtomicBytes {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][AllowEmptyCollection()][byte[]]$Bytes
    )
    $directory = Split-Path -Parent $Path
    [void][System.IO.Directory]::CreateDirectory($directory)
    $temporary = Join-Path $directory ('.' + [System.IO.Path]::GetFileName($Path) + '.' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [System.IO.File]::WriteAllBytes($temporary, $Bytes)
        if ([System.IO.File]::Exists($Path)) {
            [System.IO.File]::Replace($temporary, $Path, [NullString]::Value)
        } else {
            [System.IO.File]::Move($temporary, $Path)
        }
    } finally {
        if ([System.IO.File]::Exists($temporary)) { [System.IO.File]::Delete($temporary) }
    }
}

function Copy-AtomicFile {
    param(
        [Parameter(Mandatory)][string]$Source,
        [Parameter(Mandatory)][string]$Destination
    )
    if ((Get-FullPath $Source) -ieq (Get-FullPath $Destination)) { return }
    $directory = Split-Path -Parent $Destination
    [void][System.IO.Directory]::CreateDirectory($directory)
    $temporary = Join-Path $directory ('.' + [System.IO.Path]::GetFileName($Destination) + '.' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [System.IO.File]::Copy($Source, $temporary, $false)
        if ((Get-Sha256 $Source) -cne (Get-Sha256 $temporary)) { throw '临时文件哈希与源文件不一致。' }
        if ([System.IO.File]::Exists($Destination)) {
            [System.IO.File]::Replace($temporary, $Destination, [NullString]::Value)
        } else {
            [System.IO.File]::Move($temporary, $Destination)
        }
    } finally {
        if ([System.IO.File]::Exists($temporary)) { [System.IO.File]::Delete($temporary) }
    }
}

function Write-PatchLog {
    param(
        [Parameter(Mandatory)][string]$Directory,
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Message
    )
    [void][System.IO.Directory]::CreateDirectory($Directory)
    $line = '{0:o} {1}' -f [datetime]::Now, $Message
    Add-Content -LiteralPath (Join-Path $Directory $Name) -Value $line -Encoding UTF8
}

function Test-Version174 {
    param([Parameter(Mandatory)][string]$Path)
    $versionText = (Get-Item -LiteralPath $Path).VersionInfo.FileVersion
    $version = $null
    if (-not [version]::TryParse($versionText, [ref]$version)) { return $false }
    return $version.Major -eq 1 -and $version.Minor -eq 7 -and $version.Build -eq 4
}

function Resolve-PatchContext {
    param(
        [string]$InstallDirectory,
        [string]$UserDataDirectory,
        [switch]$RealInstallation,
        [switch]$AllowOtherVersion
    )
    $hasInstall = -not [string]::IsNullOrWhiteSpace($InstallDirectory)
    $hasUserData = -not [string]::IsNullOrWhiteSpace($UserDataDirectory)
    if ($hasInstall -xor $hasUserData) {
        throw 'InstallDirectory 与 UserDataDirectory 必须同时指定；临时测试时二者都必须显式给出。'
    }
    $explicitPaths = $hasInstall
    $real = $RealInstallation.IsPresent -or -not $explicitPaths
    if (-not $explicitPaths) {
        $key = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine,
                                                        [Microsoft.Win32.RegistryView]::Registry64)
        try {
            $uninstall = $key.OpenSubKey('SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\ZhiyiIME', $false)
            if ($null -eq $uninstall) { throw '找不到知意活动安装信息，请手动指定安装目录。' }
            try { $InstallDirectory = [string]$uninstall.GetValue('InstallLocation', '', 'DoNotExpandEnvironmentNames') }
            finally { $uninstall.Dispose() }
        } finally { $key.Dispose() }
        if ([string]::IsNullOrWhiteSpace($InstallDirectory)) { throw 'InstallLocation 为空，请手动指定安装目录。' }
        $leaf = Split-Path -Leaf ([string]$InstallDirectory).TrimEnd('\', '/')
        if (-not $AllowOtherVersion -and $leaf -notmatch '^1\.7\.4(?:\.|$)') { throw "活动安装目录不是 1.7.4 版本目录：$leaf" }

        $chosen = ''
        $userKey = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser,
                                                           [Microsoft.Win32.RegistryView]::Default)
        try {
            $zhiyi = $userKey.OpenSubKey('Software\ZhiyiIME', $false)
            if ($null -ne $zhiyi) {
                try { $chosen = [string]$zhiyi.GetValue('DataDirectory', '', 'DoNotExpandEnvironmentNames') }
                finally { $zhiyi.Dispose() }
            }
        } finally { $userKey.Dispose() }
        if (-not [string]::IsNullOrWhiteSpace($chosen) -and [System.IO.Directory]::Exists($chosen)) {
            $UserDataDirectory = Join-Path $chosen 'zhiyi'
        } else {
            $UserDataDirectory = Join-Path $env:USERPROFILE 'zhiyi'
        }
    }

    $install = Get-FullPath $InstallDirectory
    $userData = Get-FullPath $UserDataDirectory
    $server = Join-Path $install 'zhiyi-server.exe'
    if (-not [System.IO.File]::Exists($server)) { throw "目标目录缺少 zhiyi-server.exe：$install" }
    if (-not [System.IO.Directory]::Exists((Join-Path $install 'data'))) { throw "目标目录缺少 data：$install" }
    if (-not $AllowOtherVersion -and -not (Test-Version174 $server)) { throw '目标服务端文件版本不是 1.7.4，拒绝操作。' }
    return [pscustomobject]@{
        InstallDirectory = $install
        UserDataDirectory = $userData
        ServerPath = $server
        ConfigPath = (Join-Path $install 'data\default.json')
        UserConfigPath = (Join-Path $userData 'default.json')
        PatchDataDirectory = (Join-Path $userData 'guyan-ngram-patch')
        ModelDestination = (Join-Path $userData 'models\guyan_16books.ngram')
        IsRealInstallation = $real
        IsIsolatedTest = -not $real
    }
}

function Read-ConfigDocument {
    param([Parameter(Mandatory)][string]$Path)
    if ([System.IO.File]::Exists($Path)) {
        $document = Read-JsonFile $Path
        if ($document -isnot [pscustomobject]) { throw 'default.json 顶层必须是 JSON 对象。' }
        return [pscustomobject]@{ Document = $document; Existed = $true }
    }
    return [pscustomobject]@{ Document = [pscustomobject]@{}; Existed = $false }
}

function Get-PatchConfigState {
    param([Parameter(Mandatory)][pscustomobject]$Document)
    $layaProperty = $Document.PSObject.Properties['laya']
    $layaExists = $null -ne $layaProperty
    if ($layaExists -and $layaProperty.Value -isnot [pscustomobject]) { throw '配置中的 laya 必须是 JSON 对象。' }
    $laya = $null
    $pathProperty = $null
    $enabledProperty = $null
    if ($layaExists) {
        $laya = $layaProperty.Value
        $pathProperty = $laya.PSObject.Properties['next_words_ngram']
        $enabledProperty = $laya.PSObject.Properties['next_words']
    }
    $originalPath = $null
    $originalEnabled = $null
    if ($null -ne $pathProperty) { $originalPath = $pathProperty.Value }
    if ($null -ne $enabledProperty) { $originalEnabled = $enabledProperty.Value }
    return [pscustomobject]@{
        original_laya_exists = $layaExists
        original_next_words_ngram_exists = $null -ne $pathProperty
        original_next_words_ngram = $originalPath
        original_next_words_exists = $null -ne $enabledProperty
        original_next_words = $originalEnabled
    }
}

function Set-PatchConfigValues {
    param(
        [Parameter(Mandatory)][pscustomobject]$Document,
        [Parameter(Mandatory)][string]$ModelPath
    )
    $layaProperty = $Document.PSObject.Properties['laya']
    if ($null -eq $layaProperty) {
        $Document | Add-Member -MemberType NoteProperty -Name 'laya' -Value ([pscustomobject]@{})
        $laya = $Document.laya
    } else {
        if ($layaProperty.Value -isnot [pscustomobject]) { throw '配置中的 laya 必须是 JSON 对象。' }
        $laya = $layaProperty.Value
    }
    $pathProperty = $laya.PSObject.Properties['next_words_ngram']
    if ($null -eq $pathProperty) {
        $laya | Add-Member -MemberType NoteProperty -Name 'next_words_ngram' -Value $ModelPath
    } else {
        $pathProperty.Value = $ModelPath
    }
    $enabledProperty = $laya.PSObject.Properties['next_words']
    if ($null -eq $enabledProperty) {
        $laya | Add-Member -MemberType NoteProperty -Name 'next_words' -Value $true
    } else {
        $enabledProperty.Value = $true
    }
}

function Test-PatchConfigValues {
    param(
        [Parameter(Mandatory)][pscustomobject]$Document,
        [Parameter(Mandatory)][string]$ModelPath
    )
    $layaProperty = $Document.PSObject.Properties['laya']
    if ($null -eq $layaProperty -or $layaProperty.Value -isnot [pscustomobject]) { return $false }
    $pathProperty = $layaProperty.Value.PSObject.Properties['next_words_ngram']
    $enabledProperty = $layaProperty.Value.PSObject.Properties['next_words']
    return $null -ne $pathProperty -and [string]$pathProperty.Value -ceq $ModelPath -and
           $null -ne $enabledProperty -and $enabledProperty.Value -eq $true
}

function Restore-PatchConfigValues {
    param(
        [Parameter(Mandatory)][pscustomobject]$Document,
        [Parameter(Mandatory)][pscustomobject]$State,
        [Parameter(Mandatory)][string]$PatchedModelPath
    )
    $layaProperty = $Document.PSObject.Properties['laya']
    if ($null -eq $layaProperty) { return }
    if ($layaProperty.Value -isnot [pscustomobject]) { throw '配置中的 laya 必须是 JSON 对象。' }
    $laya = $layaProperty.Value

    $pathProperty = $laya.PSObject.Properties['next_words_ngram']
    if ($null -ne $pathProperty -and [string]$pathProperty.Value -ceq $PatchedModelPath) {
        if ($State.original_next_words_ngram_exists) {
            $pathProperty.Value = $State.original_next_words_ngram
        } else {
            [void]$laya.PSObject.Properties.Remove('next_words_ngram')
        }
    }
    $enabledProperty = $laya.PSObject.Properties['next_words']
    if ($null -ne $enabledProperty -and $enabledProperty.Value -eq $true) {
        if ($State.original_next_words_exists) {
            $enabledProperty.Value = $State.original_next_words
        } else {
            [void]$laya.PSObject.Properties.Remove('next_words')
        }
    }
    if (-not $State.original_laya_exists -and @($laya.PSObject.Properties).Count -eq 0) {
        [void]$Document.PSObject.Properties.Remove('laya')
    }
}

function Get-TargetServerProcesses {
    param([Parameter(Mandatory)][string]$ServerPath)
    $fullPath = Get-FullPath $ServerPath
    $sessionId = (Get-Process -Id $PID).SessionId
    return @(Get-Process -Name 'zhiyi-server' -ErrorAction SilentlyContinue | Where-Object {
        if ($_.SessionId -ne $sessionId) { return $false }
        try { (Get-FullPath $_.Path) -ieq $fullPath } catch { $false }
    })
}

function Stop-TargetServer {
    param([Parameter(Mandatory)]$Context)
    $processes = @(Get-TargetServerProcesses $Context.ServerPath)
    if ($processes.Count -eq 0) { return $false }
    $helper = Join-Path $Context.InstallDirectory 'zhiyi-installer-helper.exe'
    if (-not [System.IO.File]::Exists($helper)) {
        throw '服务端正在运行，但活动安装目录没有官方 zhiyi-installer-helper.exe。请先通过知意菜单退出后台服务，再重试；脚本不会强制结束进程。'
    }
    & $helper 'stop-server' $Context.ServerPath | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "官方停止服务端命令失败，退出码 $LASTEXITCODE。" }
    $deadline = [datetime]::UtcNow.AddSeconds(30)
    do {
        if (@(Get-TargetServerProcesses $Context.ServerPath).Count -eq 0) { return $true }
        Start-Sleep -Milliseconds 200
    } while ([datetime]::UtcNow -lt $deadline)
    throw '等待目标服务端退出超时，未替换任何文件。'
}

function Start-TargetServer {
    param(
        [Parameter(Mandatory)]$Context,
        [Parameter(Mandatory)][bool]$WasRunning
    )
    if (-not $WasRunning) { return }
    $helper = Join-Path $Context.InstallDirectory 'zhiyi-installer-helper.exe'
    if (-not [System.IO.File]::Exists($helper)) {
        Write-Warning '无法找到官方启动辅助程序。请重新切换到知意输入法，TSF 会按原机制启动服务端。'
        return
    }
    & $helper 'start-server' $Context.ServerPath | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "官方启动服务端命令失败，退出码 $LASTEXITCODE。请重新切换到知意输入法启动服务端。"
    }
}

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

Export-ModuleMember -Function @(
    'Get-FullPath', 'Get-Sha256', 'Read-JsonFile', 'Write-AtomicText', 'Write-AtomicBytes',
    'Copy-AtomicFile', 'Write-PatchLog', 'Test-Version174', 'Resolve-PatchContext',
    'Read-ConfigDocument', 'Get-PatchConfigState', 'Set-PatchConfigValues', 'Test-PatchConfigValues',
    'Restore-PatchConfigValues', 'Get-TargetServerProcesses', 'Stop-TargetServer', 'Start-TargetServer',
    'Test-IsAdministrator'
)

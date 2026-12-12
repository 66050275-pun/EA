# Shared helpers for the EA Windows scripts (install, control panel, run loop).
# Must run on Windows PowerShell 5.1: no ??, no ternary, no && / ||.

function Get-EAPaths {
    param([Parameter(Mandatory = $true)][string]$Root)
    $full = [System.IO.Path]::GetFullPath($Root)
    $venv = Join-Path $full '.venv'
    $scripts = Join-Path $venv 'Scripts'
    return @{
        Root        = $full
        Venv        = $venv
        Python      = Join-Path $scripts 'python.exe'
        EaCli       = Join-Path $scripts 'ea-cli.exe'
        EaDashboard = Join-Path $scripts 'ea-dashboard.exe'
        Config      = Join-Path (Join-Path $full 'config') 'settings.toml'
        RunDir      = Join-Path (Join-Path $full 'data') 'run'
        LogDir      = Join-Path (Join-Path $full 'data') 'logs'
        Installer   = Join-Path $full 'installer'
        Startup     = [Environment]::GetFolderPath('Startup')
        Desktop     = [Environment]::GetFolderPath('Desktop')
    }
}

$script:EAModes = @('worker', 'dashboard')

function Get-EAShortcutName {
    param([string]$Mode)
    if ($Mode -eq 'worker') { return 'EA Worker.lnk' }
    if ($Mode -eq 'dashboard') { return 'EA Dashboard.lnk' }
    return 'EA MT5.lnk'
}

function New-EAShortcut {
    param(
        [Parameter(Mandatory = $true)][string]$Path,
        [Parameter(Mandatory = $true)][string]$Target,
        [string]$Arguments = '',
        [string]$WorkingDir = '',
        [int]$WindowStyle = 1,   # 1 normal, 7 minimized
        [string]$Description = ''
    )
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($Path)
    $lnk.TargetPath = $Target
    $lnk.Arguments = $Arguments
    if ($WorkingDir) { $lnk.WorkingDirectory = $WorkingDir }
    $lnk.WindowStyle = $WindowStyle
    if ($Description) { $lnk.Description = $Description }
    $lnk.Save()
}

function Get-EALoopArguments {
    param($Paths, [string]$Mode, [int]$InitialDelay = 0)
    $loop = Join-Path $Paths.Installer 'run-loop.ps1'
    return ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Minimized -File "{0}" -Mode {1} -InitialDelay {2} -Root "{3}"' -f $loop, $Mode, $InitialDelay, $Paths.Root)
}

function Get-EAPidFile {
    param($Paths, [string]$Mode)
    return (Join-Path $Paths.RunDir ($Mode + '.pid'))
}

function Get-EAProcess {
    # The loop's process, or $null. A PID only counts if that process started before the
    # PID file was written: after a reboot Windows may hand the same PID to another program.
    param($Paths, [string]$Mode)
    $file = Get-EAPidFile $Paths $Mode
    if (-not (Test-Path -LiteralPath $file)) { return $null }
    $text = Get-Content -LiteralPath $file -Raw -ErrorAction SilentlyContinue
    $id = 0
    if (-not [int]::TryParse(("" + $text).Trim(), [ref]$id)) { return $null }
    $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($null -eq $proc) { return $null }
    try { $started = $proc.StartTime } catch { return $null }
    $written = (Get-Item -LiteralPath $file).LastWriteTime
    if ($started -gt $written.AddSeconds(5)) { return $null }
    return $proc
}

function Get-EAProcessState {
    param($Paths, [string]$Mode)
    if ($null -ne (Get-EAProcess $Paths $Mode)) { return 'running' }
    return 'stopped'
}

function Test-EAAutostart {
    param($Paths)
    if (-not $Paths.Startup) { return $false }
    return (Test-Path -LiteralPath (Join-Path $Paths.Startup (Get-EAShortcutName 'worker')))
}

function Set-EAAutostart {
    param($Paths, [bool]$Enabled)
    foreach ($mode in $script:EAModes) {
        $lnk = Join-Path $Paths.Startup (Get-EAShortcutName $mode)
        if ($Enabled) {
            # wait 90 s after logon so MT5 has started before the worker connects
            New-EAShortcut -Path $lnk -Target 'powershell.exe' -Arguments (Get-EALoopArguments $Paths $mode 90) `
                -WorkingDir $Paths.Root -WindowStyle 7 -Description ('EA ' + $mode + ' (autostart)')
        }
        elseif (Test-Path -LiteralPath $lnk) {
            Remove-Item -LiteralPath $lnk -Force
        }
    }
}

function Start-EA {
    param($Paths)
    Set-EAAutostart $Paths $true
    foreach ($mode in $script:EAModes) {
        if ($null -eq (Get-EAProcess $Paths $mode)) {
            Start-Process -FilePath 'powershell.exe' -ArgumentList (Get-EALoopArguments $Paths $mode 0) `
                -WorkingDirectory $Paths.Root -WindowStyle Minimized | Out-Null
        }
    }
}

function Stop-EA {
    # Stops worker + dashboard (whole process tree) and turns autostart off. MT5 is left running.
    param($Paths)
    Set-EAAutostart $Paths $false
    foreach ($mode in $script:EAModes) {
        $proc = Get-EAProcess $Paths $mode
        if ($null -ne $proc) {
            & taskkill.exe /PID $proc.Id /T /F | Out-Null
        }
        $file = Get-EAPidFile $Paths $mode
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file -Force }
    }
}

function Get-EAJournalInfo {
    # Latest AI cycle and open-position count, read from the journal (no MT5 connection).
    param($Paths)
    if (-not (Test-Path -LiteralPath $Paths.Python)) { return $null }
    if (-not (Test-Path -LiteralPath $Paths.Config)) { return $null }
    $code = "import json;from ea.config import load_config;from ea.journal import Journal;" +
            "c=load_config('config/settings.toml');j=Journal(c.journal_path);s=j.latest_snapshot();" +
            "print(json.dumps({'ai':j.get_json('ai_cycle_latest'),'open_positions':(len(s['positions']) if s else None)}))"
    Push-Location -LiteralPath $Paths.Root
    try {
        $out = & $Paths.Python -c $code 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        return (($out | Out-String) | ConvertFrom-Json)
    }
    catch { return $null }
    finally { Pop-Location }
}

function Get-EAStatus {
    param($Paths, [switch]$SkipJournal)
    $info = $null
    if (-not $SkipJournal) { $info = Get-EAJournalInfo $Paths }
    $ai = $null
    $positions = $null
    if ($null -ne $info) {
        $ai = $info.ai
        $positions = $info.open_positions
    }
    return [pscustomobject]@{
        mt5            = (@(Get-Process -Name 'terminal64' -ErrorAction SilentlyContinue).Count -gt 0)
        worker         = (Get-EAProcessState $Paths 'worker')
        dashboard      = (Get-EAProcessState $Paths 'dashboard')
        autostart      = (Test-EAAutostart $Paths)
        ai             = $ai
        open_positions = $positions
    }
}

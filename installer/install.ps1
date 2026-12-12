# EA installer / updater for Windows (PC or VPS). Safe to run again: it updates the code and
# never touches config\settings.toml, data\ or your API key unless you ask.
# Usually started by double-clicking EA-Setup.cmd.
param(
    [string]$InstallDir = 'C:\EA',
    [string]$Branch = 'main',
    [string]$SourceDir = '',       # use a local copy of the repository instead of downloading (CI/testing)
    [switch]$NonInteractive,       # no prompts (API key step skipped)
    [switch]$SkipMT5,              # skip copying/compiling the MT5 calendar service
    [switch]$NoStart,              # do not start worker/dashboard at the end
    [switch]$Uninstall             # remove shortcuts + autostart (keeps the folder, config and data)
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # makes Invoke-WebRequest much faster on PowerShell 5.1
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Repo = '66050275-pun/EA'
$PythonFallbackUrl = 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe'
$script:Warnings = New-Object System.Collections.ArrayList

function Step([string]$m) { Write-Host ''; Write-Host ('== ' + $m) -ForegroundColor Cyan }
function Ok([string]$m) { Write-Host ('  [OK] ' + $m) -ForegroundColor Green }
function Warn([string]$m) { Write-Host ('  [!]  ' + $m) -ForegroundColor Yellow; [void]$script:Warnings.Add($m) }
function Fail([string]$m) { Write-Host ('  [X]  ' + $m) -ForegroundColor Red; throw $m }

function Update-SessionPath {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user) | Where-Object { $_ }) -join ';'
}

# ------------------------------------------------------------------ Python
$PyCheck = "import sys,struct;print(int((3,11)<=sys.version_info[:2]<=(3,13) and struct.calcsize('P')==8))"

function Test-Python([string]$Exe, [string[]]$Pre) {
    try {
        $out = & $Exe @Pre -c $PyCheck 2>$null
        return ($LASTEXITCODE -eq 0 -and ('' + $out).Trim() -eq '1')
    }
    catch { return $false }
}

function Find-Python {
    $candidates = @(
        @{ Exe = 'py'; Pre = @('-3.12') },
        @{ Exe = 'py'; Pre = @('-3.11') },
        @{ Exe = 'py'; Pre = @('-3.13') },
        @{ Exe = 'python'; Pre = @() }
    )
    foreach ($v in @('312', '311', '313')) {
        $p = Join-Path $env:LOCALAPPDATA ('Programs\Python\Python' + $v + '\python.exe')
        $candidates += @{ Exe = $p; Pre = @() }
    }
    foreach ($c in $candidates) {
        if (Test-Python $c.Exe $c.Pre) { return $c }   # the Microsoft Store "python" stub fails this test
    }
    return $null
}

function Install-Python {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host '  installing Python 3.12 with winget (per-user)...'
        & winget install -e --id Python.Python.3.12 --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Host
        Update-SessionPath
        $found = Find-Python
        if ($null -ne $found) { return $found }
    }
    Write-Host '  downloading Python 3.12 from python.org...'
    $exe = Join-Path $env:TEMP 'python-3.12-amd64.exe'
    Invoke-WebRequest -UseBasicParsing -Uri $PythonFallbackUrl -OutFile $exe
    $p = Start-Process -FilePath $exe -ArgumentList '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_launcher=1', 'Include_test=0' -Wait -PassThru
    if ($p.ExitCode -ne 0) { Fail ('Python installer exit code ' + $p.ExitCode) }
    Update-SessionPath
    return (Find-Python)
}

# ------------------------------------------------------------------ code
function Copy-Source([string]$From, [string]$To) {
    New-Item -ItemType Directory -Force -Path $To | Out-Null
    # never overwrite the user's venv, data or settings
    & robocopy.exe $From $To /E /XD .venv data .git .superpowers __pycache__ /XF settings.toml /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail ('copying files failed (robocopy code ' + $LASTEXITCODE + ')') }
    $global:LASTEXITCODE = 0
}

function Get-Source {
    if ($SourceDir) { return (Resolve-Path -LiteralPath $SourceDir).Path }
    $zip = Join-Path $env:TEMP ('ea-' + ($Branch -replace '[^A-Za-z0-9._-]', '-') + '.zip')
    $url = 'https://github.com/' + $Repo + '/archive/refs/heads/' + $Branch + '.zip'
    Write-Host ('  downloading ' + $url)
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $zip
    $tmp = Join-Path $env:TEMP ('ea-src-' + [guid]::NewGuid().ToString('N'))
    Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
    $inner = Get-ChildItem -LiteralPath $tmp -Directory | Select-Object -First 1
    if ($null -eq $inner) { Fail 'downloaded ZIP is empty' }
    return $inner.FullName
}

# ------------------------------------------------------------------ MT5 calendar service
function Install-MT5Service([string]$Mq5) {
    $terminals = @()
    $base = Join-Path $env:APPDATA 'MetaQuotes\Terminal'
    $dirs = @(Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'MQL5\Services') })
    if ($dirs.Count -eq 0) {
        Warn 'MT5 data folder not found: open MetaTrader 5 once (and log in), then run EA-Setup again.'
        return $terminals
    }
    foreach ($d in $dirs) {
        $dst = Join-Path $d.FullName 'MQL5\Services\EA_CalendarExport.mq5'
        Copy-Item -LiteralPath $Mq5 -Destination $dst -Force
        $origin = Join-Path $d.FullName 'origin.txt'
        if (-not (Test-Path -LiteralPath $origin)) {
            Warn ('copied service to ' + $dst + ' but origin.txt is missing: compile it in MetaEditor (F7).')
            continue
        }
        $installPath = (Get-Content -LiteralPath $origin -Raw).Trim()
        $editor = Join-Path $installPath 'MetaEditor64.exe'
        $terminal = Join-Path $installPath 'terminal64.exe'
        if (Test-Path -LiteralPath $terminal) { $terminals += $terminal }
        if (-not (Test-Path -LiteralPath $editor)) {
            Warn ('MetaEditor64.exe not found in ' + $installPath + ': compile EA_CalendarExport.mq5 in MetaEditor (F7).')
            continue
        }
        $ex5 = [System.IO.Path]::ChangeExtension($dst, '.ex5')
        $log = Join-Path $env:TEMP 'ea_calendar_compile.log'
        Remove-Item -LiteralPath $ex5, $log -Force -ErrorAction SilentlyContinue
        Start-Process -FilePath $editor -ArgumentList ('/compile:"' + $dst + '"'), ('/log:"' + $log + '"') -Wait -WindowStyle Hidden
        $logText = ''
        if (Test-Path -LiteralPath $log) { $logText = Get-Content -LiteralPath $log -Raw }
        if ((Test-Path -LiteralPath $ex5) -and ($logText -match 'Result:\s*0 error')) {
            Ok ('calendar service compiled for ' + $installPath)
        }
        else {
            Warn ('calendar service did not compile cleanly in ' + $installPath + '. MetaEditor log: ' + $log)
            if ($logText) { Write-Host ($logText.Trim().Split("`n") | Select-Object -Last 6 | Out-String) }
        }
    }
    return $terminals
}

# ------------------------------------------------------------------ API key
function Set-ApiKey {
    $name = 'MAXPLUS_API_KEY'
    $current = [Environment]::GetEnvironmentVariable($name, 'User')
    if ($NonInteractive) {
        if ($current) { Ok ($name + ' is set') } else { Warn ($name + ' not set (non-interactive): the AI cycle stays off until you set it.') }
        return
    }
    if ($current) {
        $answer = Read-Host ('  ' + $name + ' is already set. Replace it? (y/N)')
        if ($answer -notmatch '^(y|yes)$') { Ok 'keeping the existing API key'; return }
    }
    $secure = Read-Host '  Paste your maxplus API key (input hidden, Enter = skip)' -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if (-not $plain) { Warn 'no API key entered: the AI cycle stays off until you run EA-Setup again.'; return }
    [Environment]::SetEnvironmentVariable($name, $plain, 'User')
    $env:MAXPLUS_API_KEY = $plain
    $plain = $null
    Ok 'API key saved for your Windows user (not printed, not in any file)'
}

# ------------------------------------------------------------------ shortcuts
function New-DesktopShortcuts($Paths) {
    $ps = 'powershell.exe'
    New-EAShortcut -Path (Join-Path $Paths.Desktop 'EA Control.lnk') -Target $ps `
        -Arguments ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $Paths.Installer 'ea-panel.ps1') + '"') `
        -WorkingDir $Paths.Root -WindowStyle 7 -Description 'EA: Start / Stop'
    New-EAShortcut -Path (Join-Path $Paths.Desktop 'EA Check.lnk') -Target $ps `
        -Arguments ('-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Paths.Installer 'ea-control.ps1') + '" -Action check') `
        -WorkingDir $Paths.Root -Description 'EA: check MT5, calendar and AI'
    New-EAShortcut -Path (Join-Path $Paths.Desktop 'EA Update.lnk') -Target 'cmd.exe' `
        -Arguments ('/c "' + (Join-Path $Paths.Root 'EA-Setup.cmd') + '"') -WorkingDir $Paths.Root -Description 'EA: update'
    Set-Content -LiteralPath (Join-Path $Paths.Desktop 'EA Dashboard.url') -Encoding ASCII `
        -Value "[InternetShortcut]`r`nURL=http://127.0.0.1:8501/`r`n"
}

# ================================================================== main
$scriptDir = $PSScriptRoot
. (Join-Path $scriptDir 'common.ps1')
$paths = Get-EAPaths -Root $InstallDir

if ($Uninstall) {
    Step 'Uninstall'
    Stop-EA $paths
    foreach ($f in @((Join-Path $paths.Startup (Get-EAShortcutName 'mt5')),
                     (Join-Path $paths.Desktop 'EA Control.lnk'), (Join-Path $paths.Desktop 'EA Check.lnk'),
                     (Join-Path $paths.Desktop 'EA Update.lnk'), (Join-Path $paths.Desktop 'EA Dashboard.url'))) {
        if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f -Force }
    }
    Ok ('removed autostart and shortcuts; ' + $paths.Root + ' (config, data, journal) was kept')
    exit 0
}

Write-Host 'EA installer' -ForegroundColor White
Write-Host ('Install folder: ' + $paths.Root)

$wasRunning = $false
if (Test-Path -LiteralPath $paths.Installer) {
    $wasRunning = ((Get-EAProcessState $paths 'worker') -eq 'running') -or ((Get-EAProcessState $paths 'dashboard') -eq 'running')
    if ($wasRunning) {
        Step 'Stopping the running EA for the update'
        Stop-EA $paths
        Ok 'stopped (will start again at the end)'
    }
}

Step '1/8 Python 3.11-3.13 (64-bit)'
$py = Find-Python
if ($null -eq $py) { $py = Install-Python }
if ($null -eq $py) { Fail 'could not find or install 64-bit Python 3.11-3.13. Install Python 3.12 from python.org and run again.' }
Ok ('using ' + $py.Exe + ' ' + ($py.Pre -join ' '))

Step '2/8 EA code'
$src = Get-Source
Copy-Source $src $paths.Root
. (Join-Path $paths.Installer 'common.ps1')   # reload helpers from the updated copy
Ok ('code updated in ' + $paths.Root + ' (config, data and .venv untouched)')

Step '3/8 Python environment and packages'
if (-not (Test-Path -LiteralPath $paths.Python)) {
    & $py.Exe @($py.Pre + @('-m', 'venv', $paths.Venv))
    if ($LASTEXITCODE -ne 0) { Fail 'could not create the virtual environment' }
}
& $paths.Python -m pip install --disable-pip-version-check -q --upgrade pip
if ($LASTEXITCODE -ne 0) { Fail 'pip upgrade failed' }
Push-Location -LiteralPath $paths.Root
try {
    & $paths.Python -m pip install --disable-pip-version-check -q -e '.[mt5,dashboard,ai]'
    if ($LASTEXITCODE -ne 0) { Fail 'installing packages failed (see the pip messages above)' }
}
finally { Pop-Location }
Ok 'packages installed'

Step '4/8 Settings'
if (-not (Test-Path -LiteralPath $paths.Config)) {
    Copy-Item -LiteralPath (Join-Path (Split-Path -Parent $paths.Config) 'settings.example.toml') -Destination $paths.Config
    Ok ('created ' + $paths.Config + ' (edit watchlist symbol names for your broker)')
}
else { Ok 'kept your existing config\settings.toml' }

Step '5/8 MT5 calendar service'
$terminals = @()
if ($SkipMT5) { Warn 'skipped (-SkipMT5)' }
else { $terminals = @(Install-MT5Service (Join-Path $paths.Root 'mql5\EA_CalendarExport.mq5')) }

Step '6/8 maxplus API key'
Set-ApiKey

Step '7/8 Shortcuts'
New-DesktopShortcuts $paths
if ($terminals.Count -gt 0) {
    New-EAShortcut -Path (Join-Path $paths.Startup (Get-EAShortcutName 'mt5')) -Target $terminals[0] `
        -WorkingDir (Split-Path -Parent $terminals[0]) -Description 'MetaTrader 5 (autostart for EA)'
    Ok 'MetaTrader 5 starts at logon'
    if ($terminals.Count -gt 1) { Warn ('several MT5 installations found; autostart uses ' + $terminals[0]) }
}
Ok 'Desktop: EA Control, EA Dashboard, EA Check, EA Update'

Step '8/8 Start'
if ($NoStart) { Warn 'not started (-NoStart)' }
else {
    Start-EA $paths
    Ok 'worker + dashboard started (minimized windows) and set to start at logon'
}

Write-Host ''
Write-Host '== Done' -ForegroundColor Cyan
if ($script:Warnings.Count -gt 0) {
    Write-Host 'Please check:' -ForegroundColor Yellow
    foreach ($w in $script:Warnings) { Write-Host ('  - ' + $w) -ForegroundColor Yellow }
}
Write-Host 'One-time steps in MetaTrader 5 (first install only):'
Write-Host '  1. Navigator (Ctrl+N) > right-click Services > Refresh > right-click EA_CalendarExport > Add Service > Start'
Write-Host '  2. Open an M5 chart once for every symbol in your watchlist (downloads recent history)'
Write-Host '  3. Tools > Options > Expert Advisors > Allow algorithmic trading'
Write-Host 'On a VPS: make Windows log in automatically after a reboot (Microsoft Sysinternals "Autologon"),'
Write-Host '  otherwise MT5 and the EA only start when someone logs in over RDP.'
Write-Host 'Then double-click "EA Check" on the Desktop.'

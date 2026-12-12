# End-to-end installer test on a real Windows machine (GitHub Actions windows-latest).
# No MT5 here: the worker will start and keep restarting (no terminal), which is what we test.
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$dir = 'C:\EA test'                      # path with a space on purpose
$installer = Join-Path $repo 'installer\install.ps1'
$script:failures = 0
function Check([string]$name, [bool]$cond) {
    if ($cond) { Write-Host ('PASS ' + $name) -ForegroundColor Green }
    else { Write-Host ('FAIL ' + $name) -ForegroundColor Red; $script:failures++ }
}
function Wait-Until([scriptblock]$cond, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) { if (& $cond) { return $true }; Start-Sleep -Seconds 2 }
    return $false
}

Write-Host '--- first install'
& $installer -SourceDir $repo -InstallDir $dir -NonInteractive -SkipMT5 -NoStart
. (Join-Path $dir 'installer\common.ps1')
$p = Get-EAPaths -Root $dir
Check 'venv python' (Test-Path -LiteralPath $p.Python)
Check 'ea-cli.exe' (Test-Path -LiteralPath $p.EaCli)
Check 'ea-dashboard.exe' (Test-Path -LiteralPath $p.EaDashboard)
Check 'settings.toml created' (Test-Path -LiteralPath $p.Config)
Check 'desktop EA Control' (Test-Path -LiteralPath (Join-Path $p.Desktop 'EA Control.lnk'))
Check 'desktop EA Check' (Test-Path -LiteralPath (Join-Path $p.Desktop 'EA Check.lnk'))
Check 'desktop EA Dashboard' (Test-Path -LiteralPath (Join-Path $p.Desktop 'EA Dashboard.url'))
Check 'no autostart with -NoStart' (-not (Test-EAAutostart $p))
& $p.EaCli --help | Out-Null
Check 'ea-cli runs' ($LASTEXITCODE -eq 0)

Write-Host '--- re-install keeps settings'
Add-Content -LiteralPath $p.Config -Value "`n# ci-marker-keep-me"
& $installer -SourceDir $repo -InstallDir $dir -NonInteractive -SkipMT5 -NoStart
Check 'settings.toml kept on update' ((Get-Content -LiteralPath $p.Config -Raw) -match 'ci-marker-keep-me')

Write-Host '--- stale pid file'
New-Item -ItemType Directory -Force -Path $p.RunDir | Out-Null
$other = Start-Process -FilePath 'notepad.exe' -PassThru
Set-Content -LiteralPath (Get-EAPidFile $p 'worker') -Value $other.Id
(Get-Item -LiteralPath (Get-EAPidFile $p 'worker')).LastWriteTime = (Get-Date).AddHours(-3)
Check 'reused pid is not "running"' ((Get-EAProcessState $p 'worker') -eq 'stopped')
Stop-Process -Id $other.Id -Force
Remove-Item -LiteralPath (Get-EAPidFile $p 'worker') -Force

Write-Host '--- start'
& (Join-Path $dir 'installer\ea-control.ps1') -Action start
Check 'autostart on after start' (Test-EAAutostart $p)
Check 'worker running' (Wait-Until { (Get-EAProcessState $p 'worker') -eq 'running' } 60)
Check 'dashboard running' (Wait-Until { (Get-EAProcessState $p 'dashboard') -eq 'running' } 60)
$http = Wait-Until { try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8501/' -TimeoutSec 5).StatusCode -eq 200 } catch { $false } } 120
Check 'dashboard answers on 127.0.0.1:8501' $http
Check 'worker log written' (Wait-Until { @(Get-ChildItem -LiteralPath $p.LogDir -Filter 'worker-*.log' -ErrorAction SilentlyContinue).Count -gt 0 } 60)
$json = & (Join-Path $dir 'installer\ea-control.ps1') -Action status -Json | Out-String | ConvertFrom-Json
Check 'status json' ($json.worker -eq 'running' -and $json.dashboard -eq 'running' -and $json.autostart)

Write-Host '--- stop (also while the worker loop is in its restart back-off)'
Start-Sleep -Seconds 20
& (Join-Path $dir 'installer\ea-control.ps1') -Action stop
Check 'worker stopped' (Wait-Until { (Get-EAProcessState $p 'worker') -eq 'stopped' } 30)
Check 'dashboard stopped' (Wait-Until { (Get-EAProcessState $p 'dashboard') -eq 'stopped' } 30)
Check 'no ea-dashboard process left' (Wait-Until { @(Get-Process -Name 'ea-dashboard' -ErrorAction SilentlyContinue).Count -eq 0 } 30)
Check 'autostart off after stop' (-not (Test-EAAutostart $p))
Start-Sleep -Seconds 70
Check 'loop did not come back' ((Get-EAProcessState $p 'worker') -eq 'stopped')

Write-Host '--- control window builds'
$panel = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'installer\ea-panel.ps1') -NoShow
Check 'panel builds' (($panel | Out-String) -match 'panel ok')

Write-Host '--- python.org fallback installer URL'
$head = try { (Invoke-WebRequest -UseBasicParsing -Method Head 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe').StatusCode } catch { 0 }
Check 'python.org fallback URL reachable' ($head -eq 200)

Write-Host '--- unit tests on Windows'
Push-Location -LiteralPath $dir
& $p.Python -m pip install -q pytest
& $p.Python -m pytest -q -p no:cacheprovider
$pytestCode = $LASTEXITCODE
Pop-Location
Check 'pytest on Windows' ($pytestCode -eq 0)

Write-Host '--- uninstall'
& $installer -InstallDir $dir -Uninstall
Check 'shortcuts removed' (-not (Test-Path -LiteralPath (Join-Path $p.Desktop 'EA Control.lnk')))
Check 'config kept after uninstall' (Test-Path -LiteralPath $p.Config)

if ($script:failures -gt 0) { Write-Host ("$script:failures check(s) failed") -ForegroundColor Red; exit 1 }
Write-Host 'all installer checks passed' -ForegroundColor Green

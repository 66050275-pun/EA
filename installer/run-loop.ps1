# Keeps the EA worker or dashboard running: restarts it 60 s after it exits or crashes
# (e.g. MT5 not open yet after logon). Writes data\run\<mode>.pid and data\logs\<mode>-yyyyMMdd.log.
param(
    [ValidateSet('worker', 'dashboard')][string]$Mode = 'worker',
    [int]$InitialDelay = 0,
    [int]$RestartDelay = 60,
    [string]$Root = ''
)

. (Join-Path $PSScriptRoot 'common.ps1')
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$paths = Get-EAPaths -Root $Root

try { $Host.UI.RawUI.WindowTitle = 'EA ' + $Mode + ' (close this window = stop)' } catch { }
New-Item -ItemType Directory -Force -Path $paths.RunDir, $paths.LogDir | Out-Null

$existing = Get-EAProcess $paths $Mode
if ($null -ne $existing -and $existing.Id -ne $PID) {
    Write-Host ('EA ' + $Mode + ' is already running (PID ' + $existing.Id + '). Exiting.')
    exit 0
}
Set-Content -LiteralPath (Get-EAPidFile $paths $Mode) -Value $PID -Encoding ASCII

$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location -LiteralPath $paths.Root

if ($InitialDelay -gt 0) {
    Write-Host ('Waiting ' + $InitialDelay + ' s before starting (let MT5 start first)...')
    Start-Sleep -Seconds $InitialDelay
}

while ($true) {
    $log = Join-Path $paths.LogDir ('{0}-{1:yyyyMMdd}.log' -f $Mode, (Get-Date))
    ('{0:s} starting {1}' -f (Get-Date), $Mode) | Tee-Object -FilePath $log -Append
    if ($Mode -eq 'worker') {
        & $paths.EaCli worker 2>&1 | ForEach-Object { '' + $_ } | Tee-Object -FilePath $log -Append
    }
    else {
        & $paths.EaDashboard 2>&1 | ForEach-Object { '' + $_ } | Tee-Object -FilePath $log -Append
    }
    $code = $LASTEXITCODE
    ('{0:s} {1} exited (code {2}); restarting in {3} s' -f (Get-Date), $Mode, $code, $RestartDelay) |
        Tee-Object -FilePath $log -Append
    Start-Sleep -Seconds $RestartDelay
}

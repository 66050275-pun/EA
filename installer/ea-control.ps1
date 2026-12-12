# EA control from the command line (the EA Control window uses the same functions).
#   ea-control.ps1 -Action start    start worker + dashboard, autostart at logon ON
#   ea-control.ps1 -Action stop     stop worker + dashboard, autostart OFF (MT5 keeps running)
#   ea-control.ps1 -Action status   show what is running [-Json]
#   ea-control.ps1 -Action check    ea-cli status + calendar + ai-check, then wait for Enter
param(
    [ValidateSet('start', 'stop', 'status', 'check')][string]$Action = 'status',
    [switch]$Json,
    [string]$Root = ''
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$paths = Get-EAPaths -Root $Root

switch ($Action) {
    'start' {
        Start-EA $paths
        Write-Host 'EA started: worker + dashboard (minimized windows). Autostart at logon: ON.'
    }
    'stop' {
        Stop-EA $paths
        Write-Host 'EA stopped: worker + dashboard. Autostart at logon: OFF. MT5 keeps running.'
    }
    'status' {
        $s = Get-EAStatus $paths
        if ($Json) { $s | ConvertTo-Json -Depth 6 }
        else {
            Write-Host ('MT5        : ' + $(if ($s.mt5) { 'running' } else { 'not running' }))
            Write-Host ('Worker     : ' + $s.worker)
            Write-Host ('Dashboard  : ' + $s.dashboard)
            Write-Host ('Autostart  : ' + $(if ($s.autostart) { 'on' } else { 'off' }))
            if ($null -ne $s.ai) { Write-Host ('Last AI    : ' + $s.ai.ts + '  ' + $s.ai.status + '  ' + $s.ai.reason) }
            if ($null -ne $s.open_positions) { Write-Host ('Positions  : ' + $s.open_positions) }
        }
    }
    'check' {
        Push-Location -LiteralPath $paths.Root
        try {
            Write-Host '== ea-cli status' -ForegroundColor Cyan
            & $paths.EaCli status
            Write-Host '== ea-cli calendar' -ForegroundColor Cyan
            & $paths.EaCli calendar
            Write-Host '== ea-cli ai-check' -ForegroundColor Cyan
            & $paths.EaCli ai-check
        }
        finally { Pop-Location }
        Read-Host 'Press Enter to close' | Out-Null
    }
}

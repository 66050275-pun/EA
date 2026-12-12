# EA Control: a small window with Start / Stop buttons and status lights.
# Opened from the "EA Control" Desktop shortcut. -NoShow builds the window without showing it (tests).
param(
    [string]$Root = '',
    [switch]$NoShow
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
$paths = Get-EAPaths -Root $Root

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$font = New-Object System.Drawing.Font('Tahoma', 10)
$bold = New-Object System.Drawing.Font('Tahoma', 10, [System.Drawing.FontStyle]::Bold)
$green = [System.Drawing.Color]::FromArgb(0, 138, 23)
$gray = [System.Drawing.Color]::FromArgb(110, 110, 110)
$red = [System.Drawing.Color]::FromArgb(220, 60, 61)

$form = New-Object System.Windows.Forms.Form
$form.Text = 'EA Control'
$form.Size = New-Object System.Drawing.Size(430, 330)
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.StartPosition = 'CenterScreen'
$form.Font = $font

function New-Label([string]$text, [int]$x, [int]$y, [int]$w, $f) {
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $text
    $l.Location = New-Object System.Drawing.Point($x, $y)
    $l.Size = New-Object System.Drawing.Size($w, 24)
    if ($f) { $l.Font = $f }
    $form.Controls.Add($l)
    return $l
}

function New-Button([string]$text, [int]$x, [int]$y, [int]$w) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $text
    $b.Location = New-Object System.Drawing.Point($x, $y)
    $b.Size = New-Object System.Drawing.Size($w, 36)
    $form.Controls.Add($b)
    return $b
}

[void](New-Label 'MetaTrader 5' 20 20 150 $bold)
[void](New-Label 'Worker (บอทเทรด)' 20 50 150 $bold)
[void](New-Label 'แดชบอร์ด' 20 80 150 $bold)
$lblMt5 = New-Label '' 180 20 220 $null
$lblWorker = New-Label '' 180 50 220 $null
$lblDash = New-Label '' 180 80 220 $null
$lblAuto = New-Label '' 20 112 390 $null
$lblAi = New-Label '' 20 138 390 $null

$btnStart = New-Button '▶  Start' 20 175 185
$btnStop = New-Button '■  Stop' 215 175 185
$btnDash = New-Button 'เปิดแดชบอร์ด' 20 220 185
$btnCheck = New-Button 'ตรวจระบบ' 215 220 185

function Set-Light($label, [bool]$on, [string]$onText, [string]$offText, $offColor) {
    if ($on) { $label.Text = '●  ' + $onText; $label.ForeColor = $green }
    else { $label.Text = '●  ' + $offText; $label.ForeColor = $offColor }
}

$script:tick = 0
function Update-Status([bool]$withJournal) {
    $s = Get-EAStatus $paths -SkipJournal:(-not $withJournal)
    Set-Light $lblMt5 $s.mt5 'เปิดอยู่' 'ไม่ได้เปิด' $red
    Set-Light $lblWorker ($s.worker -eq 'running') 'ทำงาน' 'หยุด' $gray
    Set-Light $lblDash ($s.dashboard -eq 'running') 'ทำงาน' 'หยุด' $gray
    if ($s.autostart) { $lblAuto.Text = 'เปิดเองตอนล็อกอิน: เปิด' } else { $lblAuto.Text = 'เปิดเองตอนล็อกอิน: ปิด' }
    if ($withJournal) {
        $script:openPositions = $s.open_positions
        if ($null -ne $s.ai) {
            $mark = '✓'
            if ($s.ai.status -eq 'FAILED') { $mark = '✗' }
            $when = ''
            try { $when = ([datetime]::Parse($s.ai.ts)).ToLocalTime().ToString('HH:mm') } catch { $when = '' + $s.ai.ts }
            $lblAi.Text = 'AI ล่าสุด: ' + $when + ' ' + $mark + '  ' + $s.ai.reason
        }
        else { $lblAi.Text = 'AI ล่าสุด: ยังไม่มีรอบ AI' }
    }
}

$btnStart.Add_Click({
    Start-EA $paths
    Start-Sleep -Seconds 2
    Update-Status $false
})

$btnStop.Add_Click({
    Update-Status $true
    $msg = 'หยุด worker และแดชบอร์ด?' + "`r`n`r`n" +
           'ระบบจะไม่เปิดไม้ใหม่ และจะไม่เปิดเองหลังรีบูตจนกว่าจะกด Start (MT5 ยังเปิดอยู่)'
    if ($script:openPositions -gt 0) {
        $msg += "`r`n`r`n" + 'มีไม้เปิดอยู่ ' + $script:openPositions + ' ไม้: การจัดการไม้ก่อนข่าว (เลื่อน SL / ปิดไม้) จะหยุดด้วย' +
                "`r`n" + 'ถ้าแค่อยากหยุดเปิดไม้ใหม่ ให้ใช้ Kill switch ในแดชบอร์ดแทน'
    }
    $answer = [System.Windows.Forms.MessageBox]::Show($msg, 'EA Control', 'YesNo', 'Warning')
    if ($answer -eq 'Yes') {
        Stop-EA $paths
        Update-Status $false
    }
})

$btnDash.Add_Click({ Start-Process 'http://127.0.0.1:8501/' })

$btnCheck.Add_Click({
    $ctl = Join-Path $paths.Installer 'ea-control.ps1'
    Start-Process -FilePath 'powershell.exe' -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "' + $ctl + '" -Action check')
})

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 5000
$timer.Add_Tick({
    $script:tick++
    Update-Status (($script:tick % 6) -eq 0)   # journal (AI status) every 30 s, processes every 5 s
})

$script:openPositions = $null
Update-Status $true

if ($NoShow) {
    $form.Dispose()
    Write-Output 'panel ok'
    return
}
$timer.Start()
[void]$form.ShowDialog()
$timer.Stop()

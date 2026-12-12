# Windows Installer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `EA-Setup.cmd`, a one-file double-click installer and updater, plus an "EA Control" Start/Stop window, for Windows PCs and VPSes.

**Architecture:**
- The installer is a PowerShell script: `installer/install.ps1`.
- `EA-Setup.cmd` is a thin launcher that runs the local copy if present, otherwise downloads the script from `main`.
- `installer/common.ps1` holds paths and the start/stop/status logic.
- It is used by three scripts:
  - `ea-control.ps1` (CLI)
  - `ea-panel.ps1` (WinForms window)
  - `run-loop.ps1` (keep-alive loop with logs and PID file)
- Autostart uses shortcuts in the user's Startup folder.

**Tech Stack:** Windows PowerShell 5.1 (must run there), WinForms, GitHub Actions `windows-latest` for end-to-end tests, `pwsh` 7 on Linux for parse checks.

**Spec:** `docs/superpowers/specs/2026-12-12-windows-installer-design.md`

## Global Constraints
- **PowerShell 5.1 compatible:**
  - no `??`, ternary or `&&` operators;
  - `.ps1` files saved as **UTF-8 with BOM**, because 5.1 reads BOM-less files as ANSI;
  - console messages in plain English (the Thai console font is unreliable on Windows Server); the WinForms window is in Thai, font Tahoma.
- **Never overwrite** `config\settings.toml`, `data\` or `.venv\`.
- **The API key** goes only to the User environment variable `MAXPLUS_API_KEY` via `[Environment]::SetEnvironmentVariable`. It is never printed or logged.
- **No admin rights needed:** Python is installed per-user; autostart uses the Startup folder.
- **Native commands:** check `$LASTEXITCODE`; never pipe native stderr under `$ErrorActionPreference = 'Stop'`.
- **Stop** disables autostart for worker and dashboard. MT5 is never stopped.

## Review Focus
1. **Re-running the installer over an existing install:** config and key kept, venv reused. Test goes in the CI script.
2. **Python Store alias stub** ("python" opens the Microsoft Store): it must not be detected as a valid Python. Handled in the validation command.
3. **A stale PID file after a reboot** (PID reused by another process): status must not report "running". Test goes in the CI script.
4. **Stop while the loop is in its 60 s back-off sleep:** the whole process tree is killed and the loop does not come back. Test goes in the CI script.
5. **Install path with spaces:** all commands quote paths. Test goes in the CI script (`C:\EA test`).

## Ruling (from spec)
- Spec says Task Scheduler; plan uses Startup-folder shortcuts. They need no admin, cannot fail on "Access denied" on a locked-down VPS, and Start/Stop becomes create/remove shortcut. Same at-logon behaviour; run-loop gives the restart.

### Task 1: `common.ps1`, `run-loop.ps1`, `ea-control.ps1`
**Produces:**
- `Get-EAPaths -Root <dir>` → hashtable `Root`, `Venv`, `EaCli`, `EaDashboard`, `Python`, `RunDir`, `LogDir`, `Startup`, `Desktop`.
- `New-EAShortcut -Path -Target -Arguments -WorkingDir [-WindowStyle 7]`
- `Get-EAProcessState -Mode` → `running`/`stopped`. A PID counts as running only if the PID file's process is alive **and** its start time is not after the PID file's write time.
- `Start-EA -Root`, `Stop-EA -Root`, `Get-EAStatus -Root` → object with `mt5`, `worker`, `dashboard`, `ai`, `open_positions`.
- `run-loop.ps1 -Mode worker|dashboard [-InitialDelay s]`: writes the PID file and logs to `data\logs\<mode>-yyyyMMdd.log`, restarting after 60 s.
- `ea-control.ps1 -Action start|stop|status|check [-Json]`

- [ ] Parse-check all scripts with pwsh. Test `Get-EAPaths` and the status of a fake root (no PID files → stopped) under pwsh on Linux.

### Task 2: `install.ps1`, `EA-Setup.cmd`
Steps as in the spec (§ขั้นตอน 1–9), plus `-SourceDir` (CI), `-NonInteractive`, `-SkipMT5`, `-Uninstall`, `-InstallDir`.

- [ ] Parse-check, then run end-to-end in CI.

### Task 3: `ea-panel.ps1`
WinForms window: status dots refreshed every 5 s (AI status every 30 s); buttons Start, Stop (confirm, plus an open-positions warning), Open dashboard, Check.

- [ ] Parse-check; in CI, load the script in a test mode that builds the form without `ShowDialog`.

### Task 4: CI workflow and README
`.github/workflows/installer.yml` on `windows-latest`. It runs `installer/tests/ci-installer.ps1`, which covers:
- installing into `C:\EA test`;
- assertions on files and shortcuts;
- a marker in `settings.toml` kept across a re-install;
- start → PIDs alive, stop → gone and the Startup shortcuts removed;
- a stale PID file reported as stopped;
- building the panel;
- `pytest` on Windows.

README: replace the manual install with the one-file installer and the EA Control window.

- [ ] The workflow passes on GitHub Actions, checked via `gh api`.

<#
.SYNOPSIS
Promote verified `main` commits from the dev repo to the isolated stable worktree
(`echo_stable`) and restart the live Echo instance from `echo_stable\main.py`.
#>
[CmdletBinding()]
param(
    [switch]$NoRestart
)

$ErrorActionPreference = "Stop"

$ScriptDir = $PSScriptRoot
$DevRoot = Split-Path -Parent $ScriptDir
$StructureRoot = Split-Path -Parent $DevRoot
$StableRoot = Join-Path $StructureRoot "echo_stable"

Write-Host "=== Echo Promote to Stable ==="
Write-Host "Dev repo   : $DevRoot"
Write-Host "Stable tree: $StableRoot"

# 1. Verify dev repo is on `main` and clean
if (-not (Test-Path (Join-Path $DevRoot ".git"))) {
    throw "Dev repo git metadata not found at: $DevRoot"
}

$DevBranch = (& git -C $DevRoot branch --show-current).Trim()
if ($LASTEXITCODE -ne 0) {
    throw "Failed to read current branch in dev repo."
}
if ($DevBranch -ne "main") {
    throw "Dev repo must be on 'main' before promoting (current branch: '$DevBranch')."
}

$DevStatus = & git -C $DevRoot status --porcelain
if ($LASTEXITCODE -ne 0) {
    throw "Failed to check git status in dev repo."
}
if ($DevStatus) {
    Write-Host $DevStatus
    throw "Dev repo 'main' has uncommitted or untracked changes. Commit or clean them first."
}

# 2. Verify stable worktree exists and is clean
if (-not (Test-Path $StableRoot)) {
    throw "Stable worktree not found at '$StableRoot'. Create it with: git worktree add -B stable-release `"$StableRoot`" main"
}

$StableStatus = & git -C $StableRoot status --porcelain
if ($LASTEXITCODE -ne 0) {
    throw "Failed to check git status in stable worktree."
}
if ($StableStatus) {
    Write-Host $StableStatus
    throw "Stable worktree '$StableRoot' is dirty. Inspect before promoting."
}

# 3. Fast-forward stable worktree to verified `main`
$StableBranch = (& git -C $StableRoot branch --show-current).Trim()
if ($StableBranch -eq "stable-release") {
    & git -C $StableRoot merge --ff-only main
    if ($LASTEXITCODE -ne 0) {
        throw "Fast-forward merge from 'main' to 'stable-release' failed."
    }
} else {
    $MainSha = (& git -C $DevRoot rev-parse --verify main).Trim()
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to resolve 'main' commit SHA."
    }
    & git -C $StableRoot checkout --detach $MainSha
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to update detached stable worktree to $MainSha."
    }
}

$DevHead = (& git -C $DevRoot rev-parse HEAD).Trim()
$StableHead = (& git -C $StableRoot rev-parse HEAD).Trim()
if ($DevHead -ne $StableHead) {
    throw "HEAD mismatch after fast-forward: dev=$DevHead stable=$StableHead"
}
Write-Host "Stable worktree fast-forwarded cleanly to $StableHead"

# 4. Ensure shared directory junctions and synced .env exist in echo_stable
foreach ($SharedDir in @("database", "models", "llama_cpp")) {
    $SourceDir = Join-Path $DevRoot $SharedDir
    $LinkPath = Join-Path $StableRoot $SharedDir
    if (-not (Test-Path $SourceDir)) {
        throw "Expected shared directory missing in dev repo: $SourceDir"
    }
    if (-not (Test-Path $LinkPath)) {
        New-Item -ItemType Junction -Path $LinkPath -Target $SourceDir | Out-Null
        Write-Host "Created junction: $LinkPath -> $SourceDir"
    }
}

$DevEnv = Join-Path $DevRoot ".env"
$StableEnv = Join-Path $StableRoot ".env"
if (Test-Path $DevEnv) {
    $NeedEnvSync = $true
    if (Test-Path $StableEnv) {
        $Hardlinks = & fsutil hardlink list $DevEnv 2>$null
        if ($LASTEXITCODE -eq 0 -and ($Hardlinks | Where-Object { $_ -like "*\echo_stable\.env" })) {
            $NeedEnvSync = $false
        }
    }
    if ($NeedEnvSync) {
        if (Test-Path $StableEnv) {
            Remove-Item -Path $StableEnv -Force
        }
        try {
            New-Item -ItemType HardLink -Path $StableEnv -Target $DevEnv | Out-Null
            Write-Host "Linked .env via NTFS hardlink."
        } catch {
            Copy-Item -Path $DevEnv -Destination $StableEnv -Force
            Write-Host "Copied .env to stable worktree (hardlink fallback)."
        }
    }
}

if ($NoRestart) {
    Write-Host "Promotion complete (-NoRestart specified)."
    exit 0
}

# 5. Restart live Echo cleanly from echo_stable\main.py
$RuntimeVenvPythonw = Join-Path $StructureRoot "echo_runtime\venv\Scripts\pythonw.exe"
$StableVenvPythonw = Join-Path $StableRoot ".venv\Scripts\pythonw.exe"
$DevVenvPythonw = Join-Path $DevRoot ".venv\Scripts\pythonw.exe"
if (Test-Path $RuntimeVenvPythonw) {
    $PythonwPath = $RuntimeVenvPythonw
} elseif (Test-Path $StableVenvPythonw) {
    $PythonwPath = $StableVenvPythonw
} elseif (Test-Path $DevVenvPythonw) {
    $PythonwPath = $DevVenvPythonw
} else {
    $PythonwPath = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
}
if (-not $PythonwPath) {
    throw "Could not locate pythonw.exe to launch stable Echo."
}

$EchoTargetProcs = Get-CimInstance Win32_Process -Filter "name LIKE 'python%' OR name LIKE 'llama-server%'" -ErrorAction SilentlyContinue |
    Where-Object {
        $cmd = [string]$_.CommandLine
        ($cmd -match 'echo_structure[\\/](echo|echo_stable)[\\/]main\.py') -or
        ($_.Name -ieq 'llama-server.exe' -and $cmd -match 'echo_structure')
    }

foreach ($proc in $EchoTargetProcs) {
    try {
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host "Stopped existing process: $($proc.Name) (PID $($proc.ProcessId))"
    } catch {
        # Best effort if process already exited
    }
}

if ($EchoTargetProcs) {
    $deadline = (Get-Date).AddSeconds(6)
    while ((Get-Date) -lt $deadline) {
        $alive = Get-CimInstance Win32_Process -Filter "name LIKE 'python%'" -ErrorAction SilentlyContinue |
            Where-Object { [string]$_.CommandLine -match 'echo_structure[\\/](echo|echo_stable)[\\/]main\.py' }
        if (-not $alive) { break }
        Start-Sleep -Milliseconds 300
    }
}

$StableMain = Join-Path $StableRoot "main.py"
$LaunchMethod = "unknown"
$TaskName = "EchoStableLauncher"

try {
    $Action = New-ScheduledTaskAction -Execute $PythonwPath -Argument "`"$StableMain`"" -WorkingDirectory $StableRoot
    $Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    $Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
    Register-ScheduledTask -TaskName $TaskName -Action $Action -Principal $Principal -Settings $Settings -Force | Out-Null
    Start-ScheduledTask -TaskName $TaskName
    $LaunchMethod = "ScheduledTask:$TaskName"
} catch {
    Write-Warning "Scheduled Task launch failed ($($_.Exception.Message)); falling back to Explorer shortcut launch."
    $EchoLnk = Join-Path ([Environment]::GetFolderPath("Startup")) "Echo.lnk"
    if (-not (Test-Path $EchoLnk)) {
        & (Join-Path $DevRoot "install_autostart.ps1") | Out-Null
    }
    Start-Process -FilePath "explorer.exe" -ArgumentList "`"$EchoLnk`"" | Out-Null
    $LaunchMethod = "ExplorerShortcut"
}

$LaunchedProc = $null
$WaitUntil = (Get-Date).AddSeconds(6)
while ((Get-Date) -lt $WaitUntil) {
    $LaunchedProc = Get-CimInstance Win32_Process -Filter "name LIKE 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { [string]$_.CommandLine -like "*echo_stable*main.py*" } |
        Select-Object -First 1
    if ($LaunchedProc) { break }
    Start-Sleep -Milliseconds 300
}

if ($LaunchedProc) {
    Write-Host "Launched detached stable Echo via $LaunchMethod : PID $($LaunchedProc.ProcessId) -> $PythonwPath `"$StableMain`""
} else {
    Write-Host "Triggered detached launch via $LaunchMethod -> $PythonwPath `"$StableMain`""
}
